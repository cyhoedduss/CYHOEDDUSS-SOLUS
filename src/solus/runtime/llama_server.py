"""Lifecycle manager for the local llama-server (llama.cpp) subprocess."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import httpx

from solus.config import SolusConfig


class LlamaServerError(RuntimeError):
    """Raised when llama-server cannot start or becomes unavailable."""


class LlamaServerManager:
    """Manages a warm local llama-server daemon with KV cache quantization."""

    def __init__(
        self,
        config: SolusConfig,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._process: subprocess.Popen[bytes] | None = None
        self._active_model: Path | None = None
        self._http = http_client or httpx.Client(timeout=2.0)
        self._owns_http = http_client is None

    @property
    def active_model(self) -> Path | None:
        return self._active_model

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def build_command(self, model_path: Path) -> list[str]:
        """Build the llama-server CLI command with SOLUS mobile/CPU optimizations."""
        rt = self.config.load_runtime_settings()
        cmd = [
            self.config.llama_server_bin,
            "-m",
            str(model_path),
            "--host",
            self.config.host,
            "--port",
            str(self.config.port),
            "-c",
            str(rt["ctx_size"]),
            "-t",
            str(rt["threads"]),
            "-tb",
            str(rt["threads_batch"]),
            "--cache-type-k",
            self.config.kv_cache_type,
            "--cache-type-v",
            self.config.kv_cache_type,
            "--jinja",
            "--no-webui",
        ]
        return cmd

    def is_healthy(self) -> bool:
        """Check if llama-server responds with 200 OK on /health."""
        try:
            resp = self._http.get(f"{self.config.base_url}/health")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def start(
        self,
        model_name: str | None = None,
        wait: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> Path:
        """Start llama-server for the requested or default GGUF model."""
        if shutil.which(self.config.llama_server_bin) is None:
            raise LlamaServerError(
                f"Binary '{self.config.llama_server_bin}' tidak ditemukan di PATH. "
                "Pastikan llama.cpp (llama-server) sudah terpasang."
            )

        model_path = self.config.resolve_model_path(model_name)
        if model_path is None:
            raise LlamaServerError(
                f"Model GGUF tidak ditemukan di {self.config.model_dir}. "
                f"Taruh file '{self.config.default_model}' di folder tersebut."
            )

        if self.is_running and self._active_model == model_path and self.is_healthy():
            return model_path

        self.stop()
        cmd = self.build_command(model_path)
        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._active_model = model_path

        if wait:
            deadline = time.monotonic() + self.config.startup_timeout_s
            while time.monotonic() < deadline:
                if self._process.poll() is not None:
                    raise LlamaServerError(
                        f"llama-server berhenti mendadak (exit code {self._process.returncode})."
                    )
                if self.is_healthy():
                    return model_path
                sleep_fn(0.25)
            self.stop()
            raise LlamaServerError(
                f"llama-server melewati batas waktu ({self.config.startup_timeout_s}s) saat memuat {model_path.name}."
            )

        return model_path

    def restart(self, model_name: str) -> Path:
        """Hot-swap to another GGUF model."""
        self.stop()
        return self.start(model_name=model_name)

    def stop(self) -> None:
        """Terminate llama-server cleanly to free device RAM."""
        if self._process is None:
            return
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=2.0)
        self._process = None
        self._active_model = None

    def close(self) -> None:
        self.stop()
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "LlamaServerManager":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
