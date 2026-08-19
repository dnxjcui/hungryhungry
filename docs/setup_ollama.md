# Ollama Setup

_Status: placeholder — to be completed in Phase 3 (LLM integration)._

## Planned outline

- Installing Ollama on Windows, confirming it runs as a background service
  reachable at `http://localhost:11434`.
- Pulling the models: `ollama pull qwen2.5:3b` (default, fast dev) and
  `ollama pull qwen2.5:7b` (production-quality option, swap via `OLLAMA_MODEL`
  in `.env`).
- Verifying the OpenAI-compatible endpoint responds at `/v1`.
- `keep_alive` behavior: confirming whether the installed Ollama version
  honors `keep_alive` passed through the OpenAI-compatible endpoint's
  `extra_body`, or whether `llm_client.py` needs to fall back to a final
  native `/api/chat` call with `"keep_alive": 0` to guarantee unload after
  each nightly batch (see `docs/decisions.md` once resolved).
