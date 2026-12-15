"""Configuration, GGUF model discovery, and adaptive sampling presets for SOLUS."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class SamplingPreset:
    """Sampling parameters tuned for lightweight quantized local models."""

    name: str
    temperature: float
    top_p: float
    top_k: int
    min_p: float
    presence_penalty: float
    repeat_penalty: float = 1.08


SAMPLING_PRESETS: dict[str, SamplingPreset] = {
    "chat": SamplingPreset(
        name="chat",
        temperature=0.70,
        top_p=0.80,
        top_k=20,
        min_p=0.05,
        presence_penalty=1.50,
        repeat_penalty=1.08,
    ),
    "precise": SamplingPreset(
        name="precise",
        temperature=0.25,
        top_p=0.85,
        top_k=20,
        min_p=0.05,
        presence_penalty=1.10,
        repeat_penalty=1.05,
    ),
}


@dataclass(frozen=True)
class ModelInfo:
    """Metadata for a discovered local GGUF model."""

    name: str
    path: Path
    size_bytes: int

    @property
    def size_gb(self) -> float:
        return round(self.size_bytes / (1024**3), 2)


def default_threads() -> int:
    """Return a conservative CPU thread count suitable for mobile/Termux."""
    cpus = os.cpu_count() or 4
    return max(2, min(cpus, max(2, cpus // 2 + 1)))


@dataclass
class SolusConfig:
    """Central runtime configuration for CYHOEDDUSS-SOLUS."""

    home_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("SOLUS_HOME", Path.home() / "SOLUS"))
    )
    model_dir: Path | None = None
    data_dir: Path | None = None
    default_model: str = "Qwen3-1.7B-Q4_K_M.gguf"
    llama_server_bin: str = field(
        default_factory=lambda: os.environ.get("SOLUS_LLAMA_SERVER", "llama-server")
    )
    host: str = "127.0.0.1"
    port: int = 8080
    ctx_size: int = 4096
    kv_cache_type: str = "q8_0"
    threads: int = field(default_factory=default_threads)
    enable_thinking: bool = False
    max_tokens: int = 768
    startup_timeout_s: float = 45.0

    def __post_init__(self) -> None:
        if self.model_dir is None:
            env_models = os.environ.get("SOLUS_MODEL_DIR")
            self.model_dir = Path(env_models) if env_models else self.home_dir / "models"
        if self.data_dir is None:
            self.data_dir = self.home_dir / "data"

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def ensure_dirs(self) -> None:
        assert self.model_dir is not None and self.data_dir is not None
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def discover_models(self) -> list[ModelInfo]:
        """List all .gguf models in model_dir sorted by filename."""
        assert self.model_dir is not None
        if not self.model_dir.exists():
            return []
        models: list[ModelInfo] = []
        for entry in sorted(self.model_dir.glob("*.gguf")):
            if entry.is_file():
                models.append(
                    ModelInfo(
                        name=entry.name,
                        path=entry,
                        size_bytes=entry.stat().st_size,
                    )
                )
        return models

    def resolve_model_path(self, model_name: str | None = None) -> Path | None:
        """Resolve a model name or partial substring to a local GGUF path."""
        assert self.model_dir is not None
        target = model_name or self.default_model
        direct = Path(target)
        if direct.is_file():
            return direct

        in_dir = self.model_dir / target
        if in_dir.is_file():
            return in_dir

        discovered = self.discover_models()
        lowered = target.lower()
        for m in discovered:
            if lowered in m.name.lower():
                return m.path

        if model_name is None and discovered:
            return discovered[0].path
        return None
