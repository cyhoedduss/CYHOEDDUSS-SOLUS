"""Unit tests for CYHOEDDUSS-SOLUS Stage 1 runtime and config."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solus.config import MODEL_CATALOG, SolusConfig, find_catalog_model
from solus.runtime import LlamaServerManager, LocalLLMClient, strip_thinking_blocks


class TestSolusConfig(unittest.TestCase):
    def test_discover_and_resolve_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(home_dir=Path(tmp))
            cfg.ensure_dirs()
            assert cfg.model_dir is not None

            m1 = cfg.model_dir / "Qwen3-1.7B-Q4_K_M.gguf"
            m2 = cfg.model_dir / "gemma-3-1b-it-Q4_K_M.gguf"
            m1.write_bytes(b"0" * 1024)
            m2.write_bytes(b"0" * 512)

            discovered = cfg.discover_models()
            self.assertEqual(len(discovered), 2)
            self.assertEqual(cfg.resolve_model_path(), m1)
            self.assertEqual(cfg.resolve_model_path("gemma"), m2)
            self.assertIsNone(cfg.resolve_model_path("nonexistent-model"))


class TestLlamaServerManager(unittest.TestCase):
    def test_build_command_uses_q8_kv_and_jinja(self) -> None:
        cfg = SolusConfig(ctx_size=4096, threads=4, kv_cache_type="q8_0", port=8099)
        mgr = LlamaServerManager(cfg)
        cmd = mgr.build_command(Path("/models/Qwen3-1.7B-Q4_K_M.gguf"))

        self.assertIn("--cache-type-k", cmd)
        self.assertIn("q8_0", cmd)
        self.assertIn("--cache-type-v", cmd)
        self.assertIn("--jinja", cmd)
        self.assertIn("--no-webui", cmd)
        self.assertIn("8099", cmd)
        mgr.close()

    def test_is_healthy_via_mock_transport(self) -> None:
        transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"status": "ok"}))
        http = httpx.Client(transport=transport)
        mgr = LlamaServerManager(SolusConfig(), http_client=http)
        self.assertTrue(mgr.is_healthy())
        http.close()


class TestLocalLLMClient(unittest.TestCase):
    def test_strip_thinking_blocks(self) -> None:
        raw = "<think>Rencana internal dulu</think>\nHalo Partner, ada yang bisa dibantu?"
        self.assertEqual(strip_thinking_blocks(raw), "Halo Partner, ada yang bisa dibantu?")

    def test_payload_sets_non_thinking_and_cache_prompt(self) -> None:
        client = LocalLLMClient(SolusConfig())
        payload = client.build_payload([{"role": "user", "content": "Halo"}], mode="chat")
        self.assertTrue(payload["cache_prompt"])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(payload["min_p"], 0.05)
        self.assertEqual(payload["presence_penalty"], 0.0)
        client.close()

    def test_non_streaming_chat_and_tps(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode())
            self.assertFalse(body["stream"])
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Siap, Partner!"}}],
                    "timings": {"predicted_per_second": 28.456},
                    "usage": {"prompt_tokens": 42, "completion_tokens": 5},
                },
            )

        http = httpx.Client(transport=httpx.MockTransport(handler))
        client = LocalLLMClient(SolusConfig(), http_client=http)
        res = client.chat([{"role": "user", "content": "Tes"}])
        self.assertEqual(res.content, "Siap, Partner!")
        self.assertEqual(res.tokens_per_second, 28.46)
        self.assertEqual(res.prompt_tokens, 42)
        http.close()

    def test_streaming_sse_filters_think_block_and_emits_tps(self) -> None:
        sse_lines = [
            'data: {"choices":[{"delta":{"content":"<think>mik"}}]}',
            'data: {"choices":[{"delta":{"content":"ir</think>Halo "}}]}',
            'data: {"choices":[{"delta":{"content":"Partner!"}}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"timings":{"predicted_per_second":31.2}}',
            "data: [DONE]",
        ]
        sse_body = "\n".join(sse_lines).encode()

        http = httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    content=sse_body,
                )
            )
        )
        client = LocalLLMClient(SolusConfig(), http_client=http)
        chunks = list(client.stream_chat([{"role": "user", "content": "Halo"}]))
        text = "".join(c.delta for c in chunks)
        tps_values = [c.tokens_per_second for c in chunks if c.tokens_per_second is not None]

        self.assertEqual(text, "Halo Partner!")
        self.assertEqual(tps_values, [31.2])
        http.close()


    def test_streaming_sse_filters_split_think_tag(self) -> None:
        sse_lines = [
            'data: {"choices":[{"delta":{"content":"<th"}}]}',
            'data: {"choices":[{"delta":{"content":"ink>rahasia"}}]}',
            'data: {"choices":[{"delta":{"content":"</think>Halo!"}}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"timings":{"predicted_per_second":9.0}}',
            "data: [DONE]",
        ]
        http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=("\n".join(sse_lines) + "\n").encode())))
        client = LocalLLMClient(SolusConfig(), http_client=http)
        self.assertEqual("".join(c.delta for c in client.stream_chat([{"role": "user", "content": "hi"}])), "Halo!")
        client.close()
        http.close()


    def test_model_catalog_and_preferred_model(self) -> None:
        item = find_catalog_model("qwen3-4b-2507")
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.filename, "Qwen3-4B-Instruct-2507-Q4_K_M.gguf")
        self.assertGreaterEqual(len(MODEL_CATALOG), 3)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(home_dir=Path(tmp))
            cfg.ensure_dirs()
            assert cfg.model_dir is not None
            m1 = cfg.model_dir / "Qwen3-1.7B-Q4_K_M.gguf"
            m2 = cfg.model_dir / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
            m1.write_bytes(b"1")
            m2.write_bytes(b"2")
            self.assertEqual(cfg.resolve_model_path(), m1)
            cfg.set_preferred_model(m2.name)
            self.assertEqual(cfg.get_preferred_model(), m2.name)
            self.assertEqual(cfg.resolve_model_path(), m2)
            self.assertFalse(cfg.delete_local_model("../escape.gguf"))
            self.assertTrue(cfg.delete_local_model(m2.name))
            self.assertFalse(m2.exists())
            self.assertIsNone(cfg.get_preferred_model())


if __name__ == "__main__":
    unittest.main()
