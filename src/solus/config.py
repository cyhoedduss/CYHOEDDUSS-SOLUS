"""Configuration, GGUF model discovery, model catalog, and adaptive sampling presets."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx


DEFAULT_PERSONA_PROMPT = (
    "Kamu adalah SOLUS, asisten AI offline. "
    "Jawab singkat, langsung ke inti dalam bahasa Indonesia (1-2 kalimat). "
    "Jika menjawab tentang pengguna, selalu gunakan kata 'Anda' (contoh: 'Anda menyukai ...'), JANGAN gunakan 'Saya'. "
    "Dilarang basa-basi atau mengarang fakta."
)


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
        temperature=0.25,
        top_p=0.75,
        top_k=20,
        min_p=0.05,
        presence_penalty=0.0,
        repeat_penalty=1.10,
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


@dataclass(frozen=True)
class CatalogModel:
    """Curated Termux-friendly GGUF model entry available for download."""

    id: str
    name: str
    filename: str
    url: str
    size_gb: float
    ram_gb: float
    tier: str
    description: str


MODEL_CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel(
        id="gemma-3-270m",
        name="Gemma-3-270M-it",
        filename="gemma-3-270m-it-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/gemma-3-270m-it-GGUF/resolve/main/gemma-3-270m-it-Q4_K_M.gguf",
        size_gb=0.25,
        ram_gb=0.8,
        tier="Ultra Ringan (Eksperimental)",
        description="Ekstrem kecil & cepat di CPU HP, tapi Bahasa Indonesia & ikuti instruksi terbatas.",
    ),
    CatalogModel(
        id="qwen3-0.6b",
        name="Qwen3-0.6B",
        filename="Qwen3-0.6B-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf",
        size_gb=0.39,
        ram_gb=1.0,
        tier="Ultra Ringan",
        description="Kandidat sub-1B paling seimbang untuk Bahasa Indonesia & chat cepat di CPU HP.",
    ),
    CatalogModel(
        id="qwen2.5-0.5b",
        name="Qwen2.5-0.5B-Instruct",
        filename="qwen2.5-0.5b-instruct-q4_k_m.gguf",
        url="https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        size_gb=0.48,
        ram_gb=1.0,
        tier="Ultra Ringan",
        description="Sangat ringan & multibahasa, cocok untuk chat singkat; penalaran di bawah Qwen3.",
    ),
    CatalogModel(
        id="qwen3.5-0.8b",
        name="Qwen3.5-0.8B",
        filename="Qwen3.5-0.8B-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/resolve/main/Qwen3.5-0.8B-Q4_K_M.gguf",
        size_gb=0.52,
        ram_gb=1.2,
        tier="Ultra Ringan",
        description="Generasi Qwen lebih baru di kelas sub-1B untuk diuji di CPU HP.",
    ),
    CatalogModel(
        id="qwen3-1.7b",
        name="Qwen3-1.7B",
        filename="Qwen3-1.7B-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf",
        size_gb=1.11,
        ram_gb=2.0,
        tier="Tercepat di HP",
        description="Paling ringan & cepat di CPU HP (~7-9 tok/s).",
    ),
    CatalogModel(
        id="qwen2.5-3b",
        name="Qwen2.5-3B-Instruct",
        filename="qwen2.5-3b-instruct-q4_k_m.gguf",
        url="https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
        size_gb=1.97,
        ram_gb=3.2,
        tier="Seimbang",
        description="Lebih pintar dari 1.7B tanpa seberat 4B (~5-6 tok/s di CPU HP).",
    ),
    CatalogModel(
        id="qwen3-4b-2507",
        name="Qwen3-4B-Instruct-2507",
        filename="Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        size_gb=2.50,
        ram_gb=4.0,
        tier="Berat (RAM >= 6 GB)",
        description="Kualitas tinggi, tapi lambat di CPU HP (~3-4 tok/s).",
    ),
    CatalogModel(
        id="gemma-3-4b",
        name="Gemma-3-4B-it",
        filename="gemma-3-4b-it-Q4_K_M.gguf",
        url="https://huggingface.co/unsloth/gemma-3-4b-it-GGUF/resolve/main/gemma-3-4b-it-Q4_K_M.gguf",
        size_gb=2.49,
        ram_gb=4.0,
        tier="Berat (RAM >= 6 GB)",
        description="Prosa percakapan natural, tapi berat di CPU HP (~3-4 tok/s).",
    ),
)


def find_catalog_model(query: str) -> CatalogModel | None:
    """Find a curated catalog model by exact id, filename, or substring."""
    cleaned = query.strip().lower()
    if not cleaned:
        return None
    for item in MODEL_CATALOG:
        if cleaned in {item.id.lower(), item.filename.lower(), item.name.lower()}:
            return item
    for item in MODEL_CATALOG:
        if cleaned in item.id.lower() or cleaned in item.filename.lower() or cleaned in item.name.lower():
            return item
    return None


def default_threads() -> int:
    """Return CPU decode thread count (-t); defaults to 2 for mobile big.LITTLE."""
    env = os.environ.get("SOLUS_THREADS", "").strip()
    if env.isdigit() and int(env) >= 1:
        return int(env)
    return 2


def default_threads_batch() -> int:
    """Return CPU prompt/batch thread count (-tb); defaults to 4 for mobile."""
    env = os.environ.get("SOLUS_THREADS_BATCH", "").strip()
    if env.isdigit() and int(env) >= 1:
        return int(env)
    cpus = os.cpu_count() or 4
    return max(2, min(cpus, 4))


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
    threads_batch: int = field(default_factory=default_threads_batch)
    enable_thinking: bool = False
    max_tokens: int = 384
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

    @property
    def active_model_pref_path(self) -> Path:
        assert self.data_dir is not None
        return self.data_dir / "active_model.txt"

    def ensure_dirs(self) -> None:
        assert self.model_dir is not None and self.data_dir is not None
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def get_preferred_model(self) -> str | None:
        """Return persisted preferred model filename if present."""
        pref = self.active_model_pref_path
        if not pref.is_file():
            return None
        name = pref.read_text(encoding="utf-8").strip()
        return name or None

    def set_preferred_model(self, filename: str) -> None:
        """Persist preferred model filename across restarts."""
        self.ensure_dirs()
        self.active_model_pref_path.write_text(Path(filename).name, encoding="utf-8")

    @property
    def persona_path(self) -> Path:
        assert self.data_dir is not None
        return self.data_dir / "persona.txt"

    def get_persona_prompt(self) -> str:
        """Return custom persona prompt if set, otherwise DEFAULT_PERSONA_PROMPT."""
        path = self.persona_path
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        return DEFAULT_PERSONA_PROMPT

    def set_persona_prompt(self, text: str) -> str:
        """Persist custom persona prompt (or reset to default when blank/identical)."""
        cleaned = str(text or "").strip()
        if not cleaned or cleaned == DEFAULT_PERSONA_PROMPT:
            return self.reset_persona_prompt()
        self.ensure_dirs()
        self.persona_path.write_text(cleaned, encoding="utf-8")
        return cleaned

    def reset_persona_prompt(self) -> str:
        """Remove custom persona override and restore DEFAULT_PERSONA_PROMPT."""
        if self.persona_path.is_file():
            self.persona_path.unlink()
        return DEFAULT_PERSONA_PROMPT

    @property
    def runtime_settings_path(self) -> Path:
        assert self.data_dir is not None
        return self.data_dir / "runtime.json"

    def load_runtime_settings(self) -> dict[str, int]:
        """Load persisted llama-server CPU/context settings with safe fallbacks."""
        defaults: dict[str, int] = {
            "threads": max(1, int(self.threads)),
            "threads_batch": max(1, int(self.threads_batch)),
            "ctx_size": max(512, int(self.ctx_size)),
        }
        path = self.runtime_settings_path
        if not path.is_file():
            return defaults
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key, lo, hi in (
                    ("threads", 1, 16),
                    ("threads_batch", 1, 16),
                    ("ctx_size", 512, 16384),
                ):
                    val = data.get(key)
                    if val is not None:
                        defaults[key] = max(lo, min(hi, int(val)))
        except Exception:
            pass
        return defaults

    def save_runtime_settings(
        self,
        threads: int | None = None,
        threads_batch: int | None = None,
        ctx_size: int | None = None,
    ) -> dict[str, int]:
        """Persist validated llama-server CPU/context settings."""
        current = self.load_runtime_settings()
        if threads is not None:
            current["threads"] = max(1, min(16, int(threads)))
        if threads_batch is not None:
            current["threads_batch"] = max(1, min(16, int(threads_batch)))
        if ctx_size is not None:
            current["ctx_size"] = max(512, min(16384, int(ctx_size)))
        self.threads = current["threads"]
        self.threads_batch = current["threads_batch"]
        self.ctx_size = current["ctx_size"]
        self.ensure_dirs()
        self.runtime_settings_path.write_text(
            json.dumps(current, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return current

    @property
    def remote_config_path(self) -> Path:
        assert self.data_dir is not None
        return self.data_dir / "remote.json"

    def load_remote_config(self) -> dict[str, object]:
        """Load persisted remote server/client configuration."""
        defaults: dict[str, object] = {
            "mode": "local",
            "server_pin": "",
            "client_url": "",
            "client_pin": "",
            "use_tailscale": True,
        }
        path = self.remote_config_path
        if not path.is_file():
            return defaults
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except Exception:
            pass
        return defaults

    def save_remote_config(self, cfg: dict[str, object]) -> None:
        """Persist remote server/client configuration."""
        self.ensure_dirs()
        self.remote_config_path.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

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
        if model_name is None:
            preferred = self.get_preferred_model()
            if preferred and (self.model_dir / preferred).is_file():
                return self.model_dir / preferred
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

    def delete_local_model(self, filename: str) -> bool:
        """Safely delete a .gguf file inside model_dir without path traversal."""
        assert self.model_dir is not None
        safe_name = Path(filename).name
        if not safe_name or safe_name != filename or not safe_name.lower().endswith(".gguf"):
            return False
        target = self.model_dir / safe_name
        if not target.is_file():
            return False
        target.unlink()
        if self.get_preferred_model() == safe_name and self.active_model_pref_path.exists():
            self.active_model_pref_path.unlink()
        return True

    def download_catalog_model(
        self,
        item: CatalogModel,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> Path:
        """Stream-download a catalog GGUF model to .part and atomically rename."""
        self.ensure_dirs()
        assert self.model_dir is not None
        dest = self.model_dir / item.filename
        if dest.is_file():
            return dest
        part = self.model_dir / f"{item.filename}.part"
        try:
            with httpx.stream("GET", item.url, follow_redirects=True, timeout=60.0) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length") or 0)
                downloaded = 0
                with part.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb is not None:
                            progress_cb(downloaded, total)
            part.replace(dest)
            return dest
        except Exception:
            if part.exists():
                part.unlink(missing_ok=True)
            raise
