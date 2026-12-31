"""Native LiteRT-LM (.litertlm) inference engine adapter (tuned for litert-lm v0.21.0)."""

from __future__ import annotations

import contextlib
import functools
import gc
import importlib
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from solus.config import RuntimeSettings, SolusConfig, discover_litert_models
from solus.engine.base import VISION_IGNORED_NOTE, BaseEngine, EngineStatus
from solus.tools.events import emit_tool_event


def _close_native(obj: Any) -> None:
    """Safely close a native LiteRT-LM object (conversation or engine)."""
    if obj is None:
        return
    close_fn = getattr(obj, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass
        return
    exit_fn = getattr(obj, "__exit__", None)
    if callable(exit_fn):
        try:
            exit_fn(None, None, None)
        except Exception:
            pass


@contextlib.contextmanager
def _silence_stdio():
    """Silence native C++ stdout/stderr on TTY during background unload."""
    try:
        from solus.ui.loader import silence_native_stdio
    except Exception:
        yield
        return
    with silence_native_stdio():
        yield


def _extract_text(chunk: Any) -> str:
    """Extract text delta from litert_lm.Message, Contents, dict, or string chunks."""
    if chunk is None:
        return ""
    if isinstance(chunk, str):
        return chunk
    if isinstance(chunk, dict):
        content = chunk.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") in (None, "text"):
                    parts.append(str(item.get("text", "")))
                elif isinstance(item, str):
                    parts.append(item)
            return "".join(parts)
        return str(chunk.get("text", ""))
    # Direct attribute on litert_lm.Message / Content
    if hasattr(chunk, "text") and isinstance(getattr(chunk, "text"), str):
        return getattr(chunk, "text")
    for attr in ("contents", "content"):
        val = getattr(chunk, attr, None)
        if val is None:
            continue
        if isinstance(val, str):
            return val
        if hasattr(val, "text") and isinstance(val.text, str):
            return val.text
        if isinstance(val, (list, tuple)):
            parts = [_extract_text(item) for item in val]
            joined = "".join(p for p in parts if p)
            if joined:
                return joined
        # Handle litert_lm.Contents iterable wrapper
        try:
            items = list(val)
            parts = [_extract_text(item) for item in items]
            joined = "".join(p for p in parts if p)
            if joined:
                return joined
        except TypeError:
            pass
    # Fallback via to_dict() if available
    to_dict = getattr(chunk, "to_dict", None)
    if callable(to_dict):
        try:
            return _extract_text(to_dict())
        except Exception:
            pass
    return str(chunk)


class LiteRTEngine(BaseEngine):
    """Runs .litertlm models directly via the litert_lm Python API (GPU-first)."""

    engine_name = "litert"

    def __init__(self, config: SolusConfig, settings: RuntimeSettings) -> None:
        self.config = config
        self.settings = settings
        self._lock = threading.RLock()
        self._infer_lock = threading.Lock()
        self._engine: Any = None
        self._loaded_path: str = ""
        self._loaded_backend: str = ""
        self._last_error: str = ""
        self._sdk_ok: bool | None = None
        self._models_cache: list[dict[str, Any]] | None = None
        self._models_cache_ts: float = 0.0
        self._active_conv: Any = None
        self._active_conv_sig: tuple[Any, ...] | None = None
        self._inflight_conv: Any = None
        self._busy = 0
        self._idle_unloaded = False
        self._loading_count = 0
        self._warmed_path = ""
        self._warmed_backend = ""
        self._idle_timer: threading.Timer | None = None
        try:
            minutes = float(os.environ.get("SOLUS_IDLE_UNLOAD_MIN", "10"))
        except ValueError:
            minutes = 10.0
        self._idle_seconds = max(0.0, minutes * 60)
        self._active_conv_chars: int = 0

    def _import_sdk(self) -> Any:
        try:
            return importlib.import_module("litert_lm")
        except ImportError as exc:
            raise RuntimeError(
                "Paket 'litert-lm' belum tersedia di environment Python ini. "
                "Install di Termux dengan: pkg install python-numpy -y && python3 -m pip install litert-lm"
            ) from exc

    def _resolve_model_path(self) -> str:
        chosen = (self.settings.model_path or "").strip()
        if chosen and Path(chosen).exists():
            return chosen
        models = self.list_models()
        if models:
            return str(models[0]["path"])
        return chosen

    def _build_backend(self, sdk: Any) -> Any:
        backend_cls = getattr(sdk, "Backend", None)
        name = (self.settings.backend or "gpu").lower()
        if backend_cls is not None:
            if name == "gpu" and hasattr(backend_cls, "GPU"):
                return backend_cls.GPU()
            if name == "npu" and hasattr(backend_cls, "NPU"):
                return backend_cls.NPU()
            if hasattr(backend_cls, "CPU"):
                return backend_cls.CPU()
        return name

    def _sdk_available(self) -> bool:
        if self._sdk_ok is not None:
            return self._sdk_ok
        try:
            importlib.import_module("litert_lm")
            self._sdk_ok = True
        except ImportError:
            self._sdk_ok = False
        return self._sdk_ok

    def status(self) -> EngineStatus:
        with self._lock:
            is_loading = self._loading_count > 0
        if is_loading:
            model_path = self._loaded_path or self._resolve_model_path()
            model_name = Path(model_path).stem if model_path else ""
            return EngineStatus(
                online=True,
                engine=self.engine_name,
                backend=self.settings.backend,
                model=model_name,
                model_path=model_path,
                detail="memuat model...",
                extra={
                    "loaded": False,
                    "loading": True,
                    "idle_unloaded": False,
                    "sdk_available": True,
                    "cache": self.settings.cache,
                    "max_num_tokens": self.settings.max_num_tokens,
                    "cpu_threads": self.settings.cpu_threads,
                },
            )
        with self._lock:
            model_path = self._loaded_path or self._resolve_model_path()
            model_name = Path(model_path).stem if model_path else ""
            loaded = self._engine is not None
            sdk_ok = self._sdk_available()
            detail = ""
            if self._last_error:
                detail = self._last_error
            elif loaded:
                detail = f"siap ({self._loaded_backend.upper()})"
            elif not sdk_ok:
                detail = "litert-lm belum terpasang"
            elif not model_path or not Path(model_path).exists():
                detail = "file .litertlm belum ditemukan"
            else:
                detail = "siap dimuat"
            return EngineStatus(
                online=loaded or (sdk_ok and bool(model_path) and Path(model_path).exists()),
                engine=self.engine_name,
                backend=self._loaded_backend or self.settings.backend,
                model=model_name,
                model_path=model_path,
                detail=detail,
                extra={
                    "loaded": loaded,
                    "loading": False,
                    "idle_unloaded": self._idle_unloaded and not loaded,
                    "sdk_available": sdk_ok,
                    "cache": self.settings.cache,
                    "max_num_tokens": self.settings.max_num_tokens,
                    "cpu_threads": self.settings.cpu_threads,
                },
            )

    def load(self, *, quiet: bool = False) -> EngineStatus:
        with self._lock:
            self._loading_count += 1
        try:
            with self._lock:
                return self._load_locked(quiet=quiet)
        finally:
            with self._lock:
                self._loading_count = max(0, self._loading_count - 1)

    def _load_locked(self, *, quiet: bool = False) -> EngineStatus:
        if True:
            model_path = self._resolve_model_path()
            if not model_path or not Path(model_path).exists():
                self._last_error = "File model .litertlm tidak ditemukan. Letakkan di ~/SOLUS/models atau /sdcard/Download."
                raise FileNotFoundError(self._last_error)

            backend_name = (self.settings.backend or "gpu").lower()
            if (
                self._engine is not None
                and self._loaded_path == model_path
                and self._loaded_backend == backend_name
            ):
                return self.status()

            self.unload()
            sdk = self._import_sdk()
            backend_obj = self._build_backend(sdk)
            kwargs: dict[str, Any] = {
                "backend": backend_obj,
                "max_num_tokens": self.settings.max_num_tokens,
            }
            if self.settings.vision_enabled:
                kwargs["max_num_images"] = 2
                backend_cls = getattr(sdk, "Backend", None)
                if backend_cls is not None and hasattr(backend_cls, "CPU"):
                    kwargs["vision_backend"] = backend_cls.CPU()
            if self.settings.cache == "disk":
                self.config.cache_dir.mkdir(parents=True, exist_ok=True)
                kwargs["cache_dir"] = str(self.config.cache_dir)

            t0 = time.perf_counter()
            emit_tool_event("model_load", f"Memuat model ({backend_name.upper()})...", "running")
            if not quiet:
                print(
                    f"[SOLUS] Memuat {Path(model_path).name} di backend {backend_name.upper()} "
                    f"(cache={self.settings.cache}, max_ctx={self.settings.max_num_tokens})...",
                    flush=True,
                )
            try:
                engine_cls = getattr(sdk, "Engine")
                self._engine = engine_cls(model_path, **kwargs)
                self._loaded_path = model_path
                self._loaded_backend = backend_name
                self._last_error = ""
            except TypeError:
                fallback_kwargs = {"backend": backend_obj}
                if self.settings.cache == "disk":
                    fallback_kwargs["cache_dir"] = str(self.config.cache_dir)
                self._engine = getattr(sdk, "Engine")(model_path, **fallback_kwargs)
                self._loaded_path = model_path
                self._loaded_backend = backend_name
                self._last_error = ""
            except Exception as exc:
                self._last_error = str(exc)
                self._engine = None
                if not quiet:
                    print(f"[SOLUS] Gagal memuat model: {exc}", flush=True)
                raise
            self._warmup_locked(quiet=quiet)
            self._idle_unloaded = False
            self._arm_idle_timer()
            emit_tool_event("model_load", "Model siap", "done")
            if not quiet:
                print(
                    f"[SOLUS] Model siap dalam {time.perf_counter() - t0:.1f}s.",
                    flush=True,
                )
            return self.status()

    def _warmup_locked(self, *, quiet: bool = False) -> None:
        """Run a 1-token throwaway turn to warm GPU shaders and KV-cache allocator."""
        if os.environ.get("SOLUS_WARMUP", "1").strip() == "0":
            return
        engine = self._engine
        if engine is None:
            return
        if self._warmed_path == self._loaded_path and self._warmed_backend == self._loaded_backend:
            return
        if not type(engine).__module__.startswith("litert_lm"):
            return
        create_fn = getattr(engine, "create_conversation", None)
        if not callable(create_fn):
            return
        tmp_conv = None
        try:
            kwargs: dict[str, Any] = {"messages": [{"role": "system", "content": "ok"}]}
            try:
                sdk_t = self._import_sdk()
                tc_cls = getattr(sdk_t, "ThinkingConfig", None)
                if tc_cls is not None:
                    kwargs["thinking_config"] = tc_cls(enable_thinking=False)
            except Exception:
                pass
            try:
                tmp_conv = create_fn(**kwargs)
            except TypeError:
                kwargs.pop("thinking_config", None)
                try:
                    tmp_conv = create_fn(**kwargs)
                except TypeError:
                    tmp_conv = create_fn()
            send_fn = getattr(tmp_conv, "send_message", None)
            if callable(send_fn):
                try:
                    send_fn("hi", max_output_tokens=1)
                except TypeError:
                    send_fn("hi")
            self._warmed_path = self._loaded_path
            self._warmed_backend = self._loaded_backend
            if not quiet:
                print("[SOLUS] Warm-up GPU/KV-cache selesai.", flush=True)
        except Exception as exc:
            if not quiet:
                print(f"[SOLUS] Warm-up dilewati: {exc}", flush=True)
        finally:
            _close_native(tmp_conv)

    def _conv_char_budget(self, max_tokens: int) -> int:
        ctx_tokens = max(512, int(self.settings.max_num_tokens or 4096))
        out_tokens = max(64, int(max_tokens or self.settings.max_tokens or 512))
        usable_tokens = max(256, ctx_tokens - out_tokens - 256)
        return max(1024, usable_tokens * 2)

    @staticmethod
    def _trim_prior_history(
        prior: list[dict[str, str]],
        system_len: int,
        prompt_len: int,
        budget: int,
    ) -> list[dict[str, str]]:
        # Sisakan ~25% ruang untuk giliran berikutnya
        target = int(budget * 0.75)
        avail = max(0, target - system_len - prompt_len)
        kept: list[dict[str, str]] = []
        used = 0
        for msg in reversed(prior):
            size = len(msg.get("content") or "")
            if used + size > avail:
                break
            kept.append(msg)
            used += size
        kept.reverse()
        return kept

    @staticmethod
    def _tools_overhead(tools: list[Callable[..., Any]] | None) -> int:
        """Perkiraan karakter definisi tool di prompt."""
        return sum(
            len(getattr(t, "__name__", "")) + len(getattr(t, "__doc__", "") or "") + 100
            for t in tools or []
        )

    def _count_tool(
        self,
        func: Callable[..., Any],
        budget: int,
        conv_ref: list[Any] | None = None,
    ) -> Callable[..., Any]:
        """Hitung hasil tool ke konteks dan potong teks yang terlalu panjang."""
        limit = max(500, budget // 3)

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            result = func(*args, **kwargs)
            if isinstance(result, str) and len(result) > limit:
                result = result[:limit] + " …(dipotong)"
            with self._lock:
                if conv_ref is None or (conv_ref[0] is not None and self._active_conv is conv_ref[0]):
                    self._active_conv_chars += len(str(result))
            return result

        return wrapper

    def _cancel_idle_timer(self) -> None:
        with self._lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None

    def _arm_idle_timer(self) -> None:
        with self._lock:
            self._cancel_idle_timer()
            if self._engine is None or self._busy or not self._idle_seconds:
                return
            timer = threading.Timer(self._idle_seconds, lambda: self._idle_unload(timer))
            timer.daemon = True
            self._idle_timer = timer
            timer.start()

    def _idle_unload(self, timer: threading.Timer) -> None:
        with self._lock:
            if timer is not self._idle_timer or self._busy:
                return
        with _silence_stdio():
            self.unload()
        with self._lock:
            self._idle_unloaded = True

    def reset_conversation(self) -> None:
        stale = None
        with self._lock:
            if self._active_conv is not None and self._active_conv is not self._inflight_conv:
                stale = self._active_conv
            self._active_conv = None
            self._active_conv_sig = None
            self._active_conv_chars = 0
        _close_native(stale)

    def cancel_active(self) -> None:
        stale = None
        with self._lock:
            conv = self._inflight_conv or self._active_conv
            if self._active_conv is not None and self._active_conv is not self._inflight_conv:
                stale = self._active_conv
            self._active_conv = None
            self._active_conv_sig = None
            self._active_conv_chars = 0
        if conv is not None:
            cancel_fn = getattr(conv, "cancel_process", None)
            if callable(cancel_fn):
                try:
                    cancel_fn()
                except Exception:
                    pass
        _close_native(stale)

    def unload(self) -> None:
        convs_to_close: list[Any] = []
        seen_ids: set[int] = set()
        engine = None
        with self._lock:
            self._cancel_idle_timer()
            for obj in (self._active_conv, self._inflight_conv):
                if obj is not None and id(obj) not in seen_ids:
                    seen_ids.add(id(obj))
                    convs_to_close.append(obj)
            self._active_conv = None
            self._active_conv_sig = None
            self._active_conv_chars = 0
            self._inflight_conv = None
            engine = self._engine
            self._engine = None
            self._loaded_path = ""
            self._loaded_backend = ""
            self._warmed_path = ""
            self._warmed_backend = ""
        for conv in convs_to_close:
            _close_native(conv)
        convs_to_close.clear()
        if engine is not None:
            gc.collect()
            _close_native(engine)

    def list_models(self, *, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force and self._models_cache is not None and (now - self._models_cache_ts) < 15.0:
            return self._models_cache
        self._models_cache = discover_litert_models(self.config)
        self._models_cache_ts = now
        return self._models_cache

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.7,
        tools: list[Callable[..., Any]] | None = None,
        images: list[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        session_id: str | None = None,
    ) -> Iterator[str]:
        with self._lock:
            self._busy += 1
            self._cancel_idle_timer()
        # Serialisasi inferensi native agar satu objek conv C++ tidak diakses paralel.
        acquired = False
        try:
            while not acquired:
                if cancel_check and cancel_check():
                    return
                acquired = self._infer_lock.acquire(timeout=0.05)
            yield from self._stream_chat(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                tools=tools,
                images=images,
                cancel_check=cancel_check,
                session_id=session_id,
            )
        finally:
            if acquired:
                self._infer_lock.release()
            with self._lock:
                self._busy -= 1
                self._arm_idle_timer()

    def _stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.7,
        tools: list[Callable[..., Any]] | None = None,
        images: list[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        session_id: str | None = None,
    ) -> Iterator[str]:
        if not messages:
            return
        self.load()
        with self._lock:
            engine = self._engine

        system_parts = [m["content"] for m in messages if m.get("role") == "system" and m.get("content")]
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]
        if not history:
            return

        last_user = history[-1]
        prior = history[:-1]

        prompt_text = last_user["content"]
        requested_images = [img for img in (images or []) if img and Path(img).is_file()]
        vision_ignored = False
        if requested_images and not self.settings.vision_enabled:
            valid_images = []
            vision_ignored = True
            emit_tool_event("vision", "Vision nonaktif — gambar diabaikan", "done")
            print("[SOLUS] Vision nonaktif: gambar diabaikan.", flush=True)
        else:
            valid_images = requested_images

        system_joined = "\n\n".join(system_parts)
        has_images = bool(valid_images)
        budget = self._conv_char_budget(max_tokens)
        thinking_on = bool(getattr(self.settings, "thinking_enabled", False))
        conv_sig = (session_id, system_joined, bool(tools), has_images, thinking_on) if session_id else None
        conv = None
        stale_conv = None
        if conv_sig is not None:
            with self._lock:
                if self._active_conv is not None and self._active_conv_sig == conv_sig:
                    if self._active_conv_chars + len(prompt_text) <= budget:
                        conv = self._active_conv
                        self._active_conv_chars += len(prompt_text)
                    else:
                        print(
                            f"[SOLUS] Konteks conv ({self._active_conv_chars} + {len(prompt_text)} > {budget}) — reset & potong riwayat.",
                            flush=True,
                        )
                        if self._active_conv is not self._inflight_conv:
                            stale_conv = self._active_conv
                        self._active_conv = None
                        self._active_conv_sig = None
                        self._active_conv_chars = 0
        if stale_conv is not None:
            _close_native(stale_conv)

        if conv is None:
            tool_chars = self._tools_overhead(tools)
            trimmed_prior = self._trim_prior_history(
                prior, len(system_joined) + tool_chars, len(prompt_text), budget
            )
            conv_kwargs: dict[str, Any] = {}
            init_messages: list[dict[str, str]] = []
            if system_joined:
                init_messages.append({"role": "system", "content": system_joined})
            init_messages.extend(trimmed_prior)
            if init_messages:
                conv_kwargs["messages"] = init_messages

            conv_ref: list[Any] = [None]
            if tools:
                conv_kwargs["tools"] = [self._count_tool(t, budget, conv_ref) for t in tools]
                conv_kwargs["automatic_tool_calling"] = True
            if has_images:
                conv_kwargs["visual_token_budget"] = 140
            try:
                sdk_t = self._import_sdk()
                tc_cls = getattr(sdk_t, "ThinkingConfig", None)
                if tc_cls is not None:
                    conv_kwargs["thinking_config"] = tc_cls(enable_thinking=thinking_on)
            except Exception:
                pass

            try:
                conv = engine.create_conversation(**conv_kwargs)
            except TypeError:
                conv_kwargs.pop("thinking_config", None)
                conv_kwargs.pop("tools", None)
                conv_kwargs.pop("automatic_tool_calling", None)
                try:
                    conv = engine.create_conversation(**conv_kwargs)
                except TypeError:
                    conv = engine.create_conversation()
            conv_ref[0] = conv
            if conv_sig is not None:
                with self._lock:
                    self._active_conv = conv
                    self._active_conv_sig = conv_sig
                    self._active_conv_chars = (
                        len(system_joined)
                        + tool_chars
                        + sum(len(m.get("content") or "") for m in trimmed_prior)
                        + len(prompt_text)
                    )

        message_input: Any = prompt_text
        if vision_ignored:
            yield VISION_IGNORED_NOTE
        if valid_images:
            emit_tool_event("vision", "Menganalisis gambar...")
            try:
                sdk = self._import_sdk()
                content_cls = getattr(sdk, "Content", None)
                contents_cls = getattr(sdk, "Contents", None)
                if content_cls is not None and hasattr(content_cls, "ImageFile") and hasattr(content_cls, "Text"):
                    items = [content_cls.ImageFile(img) for img in valid_images]
                    items.append(content_cls.Text(prompt_text))
                    message_input = contents_cls(items) if contents_cls is not None else items
            except Exception as exc:
                print(f"[SOLUS] Peringatan gagal bungkus gambar: {exc}", flush=True)
                message_input = prompt_text
        t0 = time.perf_counter()
        emitted = 0
        with self._lock:
            self._inflight_conv = conv
        try:
            if hasattr(conv, "send_message_async"):
                try:
                    stream = conv.send_message_async(message_input, max_output_tokens=max_tokens)
                except TypeError:
                    stream = conv.send_message_async(message_input)
                for chunk in stream:
                    if cancel_check and cancel_check():
                        self.cancel_active()
                        break
                    text = _extract_text(chunk)
                    if text:
                        emitted += len(text)
                        yield text
            else:
                if cancel_check and cancel_check():
                    return
                try:
                    reply = conv.send_message(message_input, max_output_tokens=max_tokens)
                except TypeError:
                    reply = conv.send_message(message_input)
                text = _extract_text(reply)
                if text:
                    emitted += len(text)
                    yield text
        except Exception as exc:
            self.reset_conversation()
            print(f"[SOLUS] Error saat inferensi: {exc}", flush=True)
            raise
        finally:
            with self._lock:
                if self._inflight_conv is conv:
                    self._inflight_conv = None
                if self._active_conv is conv:
                    self._active_conv_chars += emitted
            print(f"[SOLUS] Selesai ({emitted} karakter dalam {time.perf_counter() - t0:.1f}s).", flush=True)
