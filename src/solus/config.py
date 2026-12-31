"""Configuration, paths, runtime settings, and .litertlm model discovery."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_PERSONA_PROMPT = (
    "Kamu adalah SOLUS, asisten AI offline yang ramah dan membantu. "
    "Jawab dalam Bahasa Indonesia yang jelas, singkat, dan langsung ke inti, "
    "tanpa tabel atau format rumit. "
    "Untuk hitungan, tulis langkahnya lalu hasilnya. "
    "Jika tidak tahu atau tidak yakin, katakan terus terang."
)

VALID_ENGINES = ("litert", "openai")
VALID_BACKENDS = ("gpu", "cpu", "npu")
VALID_CACHE_MODES = ("disk", "no")


def default_base_dir() -> Path:
    env_dir = os.environ.get("SOLUS_HOME", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / "SOLUS").resolve()


@dataclass
class RuntimeSettings:
    engine: str = "litert"
    model_path: str = ""
    backend: str = "gpu"
    cache: str = "disk"
    max_num_tokens: int = 4096
    cpu_threads: int = 2
    max_tokens: int = 512
    temperature: float = 0.7
    vision_enabled: bool = False
    tools_enabled: bool = False
    thinking_enabled: bool = False
    voice_mode: bool = False
    voice_lang: str = "id-ID"
    voice_name: str = ""
    voice_rate: float = 1.5
    voice_pitch: float = 1.0
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_model: str = ""

    def normalized(self) -> "RuntimeSettings":
        engine = self.engine if self.engine in VALID_ENGINES else "litert"
        backend = self.backend if self.backend in VALID_BACKENDS else "gpu"
        cache = self.cache if self.cache in VALID_CACHE_MODES else "disk"
        max_num_tokens = max(512, min(131072, int(self.max_num_tokens or 4096)))
        cpu_threads = max(1, min(16, int(self.cpu_threads or 2)))
        max_tokens = max(64, min(8192, int(self.max_tokens or 512)))
        temperature = max(0.0, min(2.0, float(self.temperature)))
        def _as_bool(val: Any) -> bool:
            if isinstance(val, bool):
                return val
            if isinstance(val, (int, float)):
                return bool(val)
            if isinstance(val, str):
                return val.strip().lower() in ("1", "true", "yes", "on")
            return False

        vision_enabled = _as_bool(self.vision_enabled)
        tools_enabled = _as_bool(self.tools_enabled)
        thinking_enabled = _as_bool(self.thinking_enabled)
        voice_mode = _as_bool(self.voice_mode)
        voice_lang = str(self.voice_lang or "id-ID").strip() or "id-ID"
        voice_name = str(self.voice_name or "").strip()
        try:
            voice_rate = max(0.7, min(1.5, float(self.voice_rate if self.voice_rate is not None else 1.0)))
        except (TypeError, ValueError):
            voice_rate = 1.0
        try:
            voice_pitch = max(0.8, min(1.2, float(self.voice_pitch if self.voice_pitch is not None else 1.0)))
        except (TypeError, ValueError):
            voice_pitch = 1.0
        return RuntimeSettings(
            engine=engine,
            model_path=str(self.model_path or "").strip(),
            backend=backend,
            cache=cache,
            max_num_tokens=max_num_tokens,
            cpu_threads=cpu_threads,
            max_tokens=max_tokens,
            temperature=temperature,
            vision_enabled=vision_enabled,
            tools_enabled=tools_enabled,
            thinking_enabled=thinking_enabled,
            voice_mode=voice_mode,
            voice_lang=voice_lang,
            voice_name=voice_name,
            voice_rate=voice_rate,
            voice_pitch=voice_pitch,
            openai_base_url=str(self.openai_base_url or "").strip().rstrip("/"),
            openai_api_key=str(self.openai_api_key or "").strip(),
            openai_model=str(self.openai_model or "").strip(),
        )

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self.normalized())
        data["openai_api_key_set"] = bool(data.pop("openai_api_key", ""))
        return data


@dataclass
class SolusConfig:
    base_dir: Path = field(default_factory=default_base_dir)
    host: str = "127.0.0.1"
    port: int = 8765
    extra_model_dirs: list[Path] = field(default_factory=list)
    _persona_cache: tuple[int | None, str] | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def data_dir(self) -> Path:
        return self.base_dir / "data"

    @property
    def models_dir(self) -> Path:
        return self.base_dir / "models"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "litert_cache"

    @property
    def uploads_dir(self) -> Path:
        if self.base_dir == default_base_dir():
            sdcard_root = Path("/sdcard/Download/cyhoedduss-solus")
            if sdcard_root.exists() or Path("/sdcard/Download").exists():
                return sdcard_root / "uploads"
        return self.data_dir / "uploads"

    @property
    def outputs_dir(self) -> Path:
        if self.base_dir == default_base_dir():
            sdcard_root = Path("/sdcard/Download/cyhoedduss-solus")
            if sdcard_root.exists() or Path("/sdcard/Download").exists():
                return sdcard_root / "outputs"
        return self.data_dir / "outputs"

    @property
    def notes_path(self) -> Path:
        # Keep custom/test base_dir isolated so pytest never touches real /sdcard catatan.md.
        if self.base_dir == default_base_dir():
            sdcard_root = Path("/sdcard/Download/cyhoedduss-solus")
            if sdcard_root.exists() or Path("/sdcard/Download").exists():
                return sdcard_root / "catatan.md"
        return self.data_dir / "catatan.md"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "solus.db"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "runtime.json"

    @property
    def persona_path(self) -> Path:
        return self.data_dir / "persona.txt"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def model_search_dirs(self) -> list[Path]:
        candidates = [*self.extra_model_dirs]
        env_dirs = os.environ.get("SOLUS_MODEL_DIRS", "").strip()
        if env_dirs:
            for raw in env_dirs.split(os.pathsep):
                if raw.strip():
                    candidates.append(Path(raw.strip()).expanduser())
        else:
            candidates.extend(
                [
                    Path("/sdcard/Download/cyhoedduss-solus"),
                    Path.home() / "storage" / "downloads" / "cyhoedduss-solus",
                ]
            )
        seen: set[str] = set()
        unique: list[Path] = []
        for path in candidates:
            key = str(path)
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def load_settings(self) -> RuntimeSettings:
        self.ensure_dirs()
        if not self.settings_path.exists():
            return RuntimeSettings()
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except Exception:
            return RuntimeSettings()
        allowed = set(RuntimeSettings.__dataclass_fields__.keys())
        filtered = {k: v for k, v in raw.items() if k in allowed}
        try:
            return RuntimeSettings(**filtered).normalized()
        except Exception:
            return RuntimeSettings()

    def save_settings(self, settings: RuntimeSettings) -> RuntimeSettings:
        self.ensure_dirs()
        clean = settings.normalized()
        self.settings_path.write_text(
            json.dumps(asdict(clean), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return clean

    def load_persona(self) -> str:
        if self.persona_path.exists():
            try:
                mtime_ns = self.persona_path.stat().st_mtime_ns
            except OSError:
                mtime_ns = None
            if self._persona_cache is not None and self._persona_cache[0] == mtime_ns:
                return self._persona_cache[1]
            text = self.persona_path.read_text(encoding="utf-8").strip()
            val = text or DEFAULT_PERSONA_PROMPT
            self._persona_cache = (mtime_ns, val)
            return val
        self._persona_cache = (None, DEFAULT_PERSONA_PROMPT)
        return DEFAULT_PERSONA_PROMPT

    def save_persona(self, text: str) -> str:
        self.ensure_dirs()
        clean = text.strip() or DEFAULT_PERSONA_PROMPT
        self.persona_path.write_text(clean + "\n", encoding="utf-8")
        try:
            mtime_ns = self.persona_path.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        self._persona_cache = (mtime_ns, clean)
        return clean


def discover_litert_models(config: SolusConfig) -> list[dict[str, Any]]:
    """Scan configured directories for *.litertlm files, deduplicating by real path/name+size."""
    found: list[dict[str, Any]] = []
    seen_real: set[str] = set()
    seen_sig: set[tuple[str, int]] = set()

    for directory in config.model_search_dirs():
        try:
            if not directory.exists() or not directory.is_dir():
                continue
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_file() or not entry.name.lower().endswith(".litertlm"):
                    continue
                real = str(entry.resolve())
                size_bytes = entry.stat().st_size
                sig = (entry.name.lower(), size_bytes)
                if real in seen_real or sig in seen_sig:
                    continue
                seen_real.add(real)
                seen_sig.add(sig)
                found.append(
                    {
                        "id": entry.stem,
                        "name": entry.name,
                        "path": str(entry),
                        "source_dir": str(directory),
                        "size_bytes": size_bytes,
                        "size_gb": round(size_bytes / (1024**3), 2),
                    }
                )
            except OSError:
                continue
    return found
