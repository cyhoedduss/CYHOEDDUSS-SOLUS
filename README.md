# CYHOEDDUSS-SOLUS

Offline, local-first personal AI assistant built for lightweight GGUF models (`Qwen3-1.7B` default) via `llama.cpp` (`llama-server`).

## Tahap 1 (Pondasi Runtime)
- `src/solus/config.py`: Konfigurasi runtime, penemuan model `.gguf`, dan profil *sampling* adaptif.
- `src/solus/runtime/llama_server.py`: Pengelola siklus hidup `llama-server` (`q8_0` KV cache, `--jinja`, auto-shutdown).
- `src/solus/runtime/client.py`: Klien `httpx` streaming SSE ke endpoint lokal + metrik `tok/s`.
- `src/solus/cli.py`: Antarmuka terminal interaktif untuk obrolan & manajemen model lokal.
