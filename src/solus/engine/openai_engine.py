"""OpenAI-compatible HTTP/SSE engine adapter (litert-lm serve, remote SOLUS, llama-server, etc.)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Iterator

from solus.config import RuntimeSettings
from solus.engine.base import BaseEngine, EngineStatus


class OpenAIEngine(BaseEngine):
    """Connects to any OpenAI-compatible /v1/chat/completions endpoint."""

    engine_name = "openai"

    def __init__(self, settings: RuntimeSettings) -> None:
        self.settings = settings
        self._last_error = ""

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.openai_api_key:
            headers["Authorization"] = f"Bearer {self.settings.openai_api_key}"
        return headers

    def _base_url(self) -> str:
        return (self.settings.openai_base_url or "http://127.0.0.1:9379").rstrip("/")

    def list_models(self) -> list[dict[str, Any]]:
        url = f"{self._base_url()}/v1/models"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            self._last_error = str(exc)
            return []
        self._last_error = ""
        items = data.get("data", []) if isinstance(data, dict) else []
        return [
            {"id": m.get("id", ""), "name": m.get("id", ""), "path": "", "size_gb": None}
            for m in items
            if isinstance(m, dict) and m.get("id")
        ]

    def status(self) -> EngineStatus:
        models = self.list_models()
        active = self.settings.openai_model or (models[0]["id"] if models else "")
        online = bool(models) or not self._last_error
        detail = f"terhubung ke {self._base_url()}" if online else self._last_error
        return EngineStatus(
            online=online and bool(not self._last_error),
            engine=self.engine_name,
            backend="remote/http",
            model=active,
            model_path=self._base_url(),
            detail=detail,
            extra={"base_url": self._base_url(), "loaded": online and not self._last_error},
        )

    def load(self) -> EngineStatus:
        return self.status()

    def unload(self) -> None:
        return None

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
        url = f"{self._base_url()}/v1/chat/completions"
        payload: dict[str, Any] = {
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if self.settings.openai_model:
            payload["model"] = self.settings.openai_model
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=self._headers(), method="POST")

        try:
            resp = urllib.request.urlopen(req, timeout=180)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            raise RuntimeError(f"HTTP {exc.code} dari server OpenAI-compatible: {err_body}") from exc
        except Exception as exc:
            raise RuntimeError(f"Gagal menghubungi {url}: {exc}") from exc

        with resp:
            for raw_line in resp:
                if cancel_check and cancel_check():
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                text = delta.get("content")
                if text:
                    yield str(text)
