"""Flexible engine registry & factory so new backends can be plugged in easily."""

from __future__ import annotations

from typing import Callable

from solus.config import RuntimeSettings, SolusConfig
from solus.engine.base import BaseEngine
from solus.engine.litert_engine import LiteRTEngine
from solus.engine.openai_engine import OpenAIEngine

EngineFactory = Callable[[SolusConfig, RuntimeSettings], BaseEngine]

_REGISTRY: dict[str, EngineFactory] = {
    "litert": lambda cfg, st: LiteRTEngine(cfg, st),
    "openai": lambda cfg, st: OpenAIEngine(st),
}


def register_engine(name: str, factory: EngineFactory) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("Nama engine tidak boleh kosong.")
    _REGISTRY[key] = factory


def available_engines() -> list[str]:
    return sorted(_REGISTRY.keys())


def create_engine(config: SolusConfig, settings: RuntimeSettings) -> BaseEngine:
    key = (settings.engine or "litert").strip().lower()
    factory = _REGISTRY.get(key)
    if factory is None:
        raise ValueError(f"Engine '{key}' tidak dikenali. Pilihan: {', '.join(available_engines())}")
    return factory(config, settings)
