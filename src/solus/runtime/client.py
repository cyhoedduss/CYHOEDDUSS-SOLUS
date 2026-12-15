"""OpenAI-compatible httpx client for local llama-server inference."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterator

import httpx

from solus.config import SAMPLING_PRESETS, SamplingPreset, SolusConfig

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def strip_thinking_blocks(text: str) -> str:
    """Remove any stray <think>...</think> blocks emitted by reasoning-capable models."""
    return _THINK_BLOCK_RE.sub("", text).strip()


def _trailing_think_prefix_len(text: str) -> int:
    tag = "<think>"
    for k in range(min(len(text), len(tag) - 1), 0, -1):
        if text.endswith(tag[:k]):
            return k
    return 0


@dataclass
class StreamChunk:
    """Single streamed token delta or final telemetry summary."""

    delta: str = ""
    done: bool = False
    tokens_per_second: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass
class ChatResponse:
    """Complete non-streamed or accumulated response from local LLM."""

    content: str
    tokens_per_second: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def normalize_messages_for_chat_template(
    messages: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Ensure at most one leading system message and strictly alternating user/assistant roles."""
    leading_system: list[str] = []
    rest_start = 0
    for idx, msg in enumerate(messages):
        if msg.get("role") == "system":
            content = str(msg.get("content") or "").strip()
            if content:
                leading_system.append(content)
            rest_start = idx + 1
        else:
            break

    normalized: list[dict[str, str]] = []
    if leading_system:
        normalized.append({"role": "system", "content": "\n\n".join(leading_system)})

    pending_system: list[str] = []
    for msg in messages[rest_start:]:
        role = str(msg.get("role") or "user")
        content = str(msg.get("content") or "")
        if role == "system":
            if content.strip():
                pending_system.append(content.strip())
            continue

        if role == "user" and pending_system:
            content = "\n\n".join(pending_system) + ("\n\n" + content if content else "")
            pending_system.clear()

        if normalized and normalized[-1]["role"] == role:
            if content:
                normalized[-1]["content"] = (
                    normalized[-1]["content"] + "\n\n" + content
                    if normalized[-1]["content"]
                    else content
                )
        else:
            normalized.append({"role": role, "content": content})

    if pending_system:
        sys_text = "\n\n".join(pending_system)
        if normalized and normalized[-1]["role"] == "user":
            normalized[-1]["content"] = (
                normalized[-1]["content"] + "\n\n" + sys_text
                if normalized[-1]["content"]
                else sys_text
            )
        else:
            normalized.append({"role": "user", "content": sys_text})

    return normalized


class LocalLLMClient:
    """Streaming and non-streaming httpx client targeting local llama-server."""

    def __init__(
        self,
        config: SolusConfig,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._http = http_client or httpx.Client(timeout=120.0)
        self._owns_http = http_client is None

    def build_payload(
        self,
        messages: list[dict[str, str]],
        mode: str = "chat",
        stream: bool = True,
        max_tokens: int | None = None,
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        preset: SamplingPreset = SAMPLING_PRESETS.get(mode, SAMPLING_PRESETS["chat"])
        thinking = self.config.enable_thinking if enable_thinking is None else enable_thinking

        payload: dict[str, Any] = {
            "model": self.config.default_model,
            "messages": normalize_messages_for_chat_template(messages),
            "stream": stream,
            "max_tokens": max_tokens or self.config.max_tokens,
            "temperature": preset.temperature,
            "top_p": preset.top_p,
            "top_k": preset.top_k,
            "min_p": preset.min_p,
            "presence_penalty": preset.presence_penalty,
            "repeat_penalty": preset.repeat_penalty,
            "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": thinking},
        }
        return payload

    def chat(
        self,
        messages: list[dict[str, str]],
        mode: str = "chat",
        max_tokens: int | None = None,
        enable_thinking: bool | None = None,
    ) -> ChatResponse:
        """Send a non-streaming chat completion request."""
        payload = self.build_payload(
            messages=messages,
            mode=mode,
            stream=False,
            max_tokens=max_tokens,
            enable_thinking=enable_thinking,
        )
        resp = self._http.post(
            f"{self.config.base_url}/v1/chat/completions",
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

        raw_content = data["choices"][0]["message"]["content"]
        content = strip_thinking_blocks(raw_content)

        timings = data.get("timings") or {}
        usage = data.get("usage") or {}
        tps = timings.get("predicted_per_second")
        return ChatResponse(
            content=content,
            tokens_per_second=round(float(tps), 2) if tps is not None else None,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        mode: str = "chat",
        max_tokens: int | None = None,
        enable_thinking: bool | None = None,
    ) -> Iterator[StreamChunk]:
        """Stream SSE deltas from llama-server and emit final tok/s telemetry."""
        payload = self.build_payload(
            messages=messages,
            mode=mode,
            stream=True,
            max_tokens=max_tokens,
            enable_thinking=enable_thinking,
        )
        with self._http.stream(
            "POST",
            f"{self.config.base_url}/v1/chat/completions",
            json=payload,
        ) as resp:
            resp.raise_for_status()
            in_think = False
            buffer = ""

            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    yield StreamChunk(done=True)
                    break

                event = json.loads(raw)
                timings = event.get("timings") or {}
                usage = event.get("usage") or {}
                choices = event.get("choices") or []
                delta_text = ""
                if choices:
                    delta_text = (choices[0].get("delta") or {}).get("content") or ""

                if delta_text:
                    buffer += delta_text
                    if "<think>" in buffer and not in_think:
                        in_think = True
                        before, _, after = buffer.partition("<think>")
                        if before:
                            yield StreamChunk(delta=before)
                        buffer = after

                    if in_think:
                        if "</think>" in buffer:
                            _, _, after = buffer.partition("</think>")
                            in_think = False
                            buffer = after.lstrip()
                        else:
                            continue

                    hold = _trailing_think_prefix_len(buffer)
                    if hold:
                        emit_part = buffer[:-hold]
                        if emit_part:
                            yield StreamChunk(delta=emit_part)
                        buffer = buffer[-hold:]
                    elif buffer:
                        yield StreamChunk(delta=buffer)
                        buffer = ""

                if timings or (choices and choices[0].get("finish_reason")):
                    tps = timings.get("predicted_per_second")
                    if buffer and not in_think:
                        yield StreamChunk(delta=buffer)
                        buffer = ""
                    yield StreamChunk(
                        done=bool(choices and choices[0].get("finish_reason")),
                        tokens_per_second=round(float(tps), 2) if tps is not None else None,
                        prompt_tokens=usage.get("prompt_tokens"),
                        completion_tokens=usage.get("completion_tokens"),
                    )

    def close(self) -> None:
        if self._owns_http:
            self._http.close()
