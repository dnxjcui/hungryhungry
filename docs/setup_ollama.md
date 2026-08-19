# Ollama Setup

## Install

Installed via the Windows installer to
`C:\Users\<username>\AppData\Local\Programs\Ollama`. It runs as a background
service reachable at `http://localhost:11434` (verify with
`curl http://localhost:11434/api/version`) and starts automatically on login
via a tray icon — no manual "start the server" step needed day to day.

## Models

```
ollama pull qwen2.5:3b   # default - fast local dev/debugging
ollama pull qwen2.5:7b   # optional - higher quality, set OLLAMA_MODEL=qwen2.5:7b in .env to use
```

`ollama list` shows what's pulled; `ollama ps` shows what's currently loaded
in memory (should be empty between batch runs - see below).

## `keep_alive` verified working

Confirmed on this machine (Ollama 0.32.14): `llm_client.unload_model()`'s
native `POST /api/chat` call with `"keep_alive": 0` does unload the model —
`ollama ps` shows nothing loaded immediately after a batch completes. The
categorization calls themselves go through the standard OpenAI-compatible
`/v1` endpoint as designed; only the final unload call uses Ollama's native
API, per the reliability note in `llm_client.py`.

## Verified end-to-end

Ran a real (non-mocked) categorization call against `qwen2.5:3b` with sample
transactions - correctly categorized and normalized merchant names (e.g.
`"SQ *TRADER JOES #123"` → `"Trader Joe's"`, category `"Groceries"`).
