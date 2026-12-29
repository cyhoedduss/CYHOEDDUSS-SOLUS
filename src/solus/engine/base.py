"""Abstract base interface for SOLUS inference engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


VISION_IGNORED_NOTE = "[Catatan: Mode Vision nonaktif, gambar diabaikan. Aktifkan dengan /vision on atau di tab Model.]\n\n"


@dataclass
class EngineStatus:
    online: bool
    engine: str
    backend: str = ""
    model: str = ""
    model_path: str = ""
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "engine": self.engine,
            "backend": self.backend,
            "model": self.model,
            "model_path": self.model_path,
            "detail": self.detail,
            **self.extra,
        }


@dataclass
class ChatStats:
    tokens: int = 0
    elapsed_s: float = 0.0
    tok_per_s: float = 0.0


class BaseEngine(ABC):
    """Contract implemented by every inference backend (LiteRT-LM, OpenAI, future plugins)."""

    engine_name: str = "base"

    @abstractmethod
    def status(self) -> EngineStatus:
        """Return current engine readiness and active model info."""

    @abstractmethod
    def load(self) -> EngineStatus:
        """Explicitly load/connect the active model or backend."""

    @abstractmethod
    def unload(self) -> None:
        """Release resources cleanly."""

    @abstractmethod
    def list_models(self) -> list[dict[str, Any]]:
        """List available models for this engine."""

    @abstractmethod
    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.7,
        tools: list[Callable[..., Any]] | None = None,
        images: list[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> Iterator[str]:
        """Yield text delta chunks for a chat completion."""
