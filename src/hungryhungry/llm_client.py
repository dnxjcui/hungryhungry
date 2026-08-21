"""Wrapper over Ollama's OpenAI-compatible endpoint, plus a guaranteed unload.

Categorization/parsing calls go through the standard OpenAI-compatible
endpoint (openai.OpenAI pointed at OLLAMA_BASE_URL). Passthrough of Ollama's
non-standard `keep_alive` field via that endpoint's `extra_body` is not
guaranteed across Ollama versions, so unload_model() makes one final, separate
call to Ollama's *native* /api/chat with "keep_alive": 0 - this is what
process_llm.py calls once at the very end of the whole nightly batch, not
after every step. See docs/setup_ollama.md for the version caveat.
"""

from __future__ import annotations

import json
import re

import requests
from openai import OpenAI

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

_OLLAMA_NATIVE_BASE_URL = config.OLLAMA_BASE_URL.removesuffix("/v1")


class LLMJSONError(Exception):
    """Raised when the model didn't return valid JSON after a retry."""


def _fix_json(text: str) -> str:
    """Attempts to fix common LLM JSON mistakes before parsing.

    Handles: code fences, Python-style multi-line string concatenation
    ("foo "\n  "bar" → "foo bar"), and trailing commas."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```\w*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        text = text.strip()
    # Python-style multi-line string concatenation: "...<ws>"<newline><ws>"..."
    text = re.sub(r'"\s*\n\s*"', "", text)
    # Trailing commas before } or ]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    return text


def _client() -> OpenAI:
    # Ollama ignores the API key but the OpenAI SDK requires a non-empty string.
    return OpenAI(base_url=config.OLLAMA_BASE_URL, api_key="ollama")


def chat_json(system_prompt: str, user_prompt: str, model: str | None = None) -> dict:
    """Calls the model with a system prompt demanding strict JSON output.

    Retries once with a stronger instruction if the first response doesn't
    parse as JSON. Raises LLMJSONError if the retry also fails.
    """
    model = model or config.OLLAMA_MODEL
    client = _client()

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    response = client.chat.completions.create(model=model, messages=messages)
    content = response.choices[0].message.content

    try:
        parsed = json.loads(_fix_json(content))
        # Every caller's prompt asks for a JSON OBJECT of a specific shape
        # (e.g. {"items_pass1": [...], ...}), but a small model sometimes
        # emits a bare JSON array instead (confirmed by a real crash - a
        # caller's response.get(...) blew up with 'list' object has no
        # attribute 'get'). Treated the same as invalid JSON: retry with a
        # stricter instruction rather than handing a caller a shape it
        # never asked for and can't safely use.
        if not isinstance(parsed, dict):
            raise json.JSONDecodeError("expected a JSON object, got " + type(parsed).__name__, content, 0)
        return parsed
    except json.JSONDecodeError:
        logger.warning("Model returned non-JSON (or the wrong JSON shape), retrying once with a stricter prompt")

    messages.append({"role": "assistant", "content": content})
    messages.append(
        {
            "role": "user",
            "content": "That was not a single valid JSON object. Return ONLY a single valid "
            "JSON object (not an array, not text) matching the exact shape requested, with "
            "no markdown formatting, no code fences, and no explanation.",
        }
    )
    retry_response = client.chat.completions.create(model=model, messages=messages)
    retry_content = retry_response.choices[0].message.content

    try:
        retry_parsed = json.loads(_fix_json(retry_content))
        if not isinstance(retry_parsed, dict):
            raise json.JSONDecodeError(
                "expected a JSON object, got " + type(retry_parsed).__name__, retry_content, 0
            )
        return retry_parsed
    except json.JSONDecodeError as exc:
        raise LLMJSONError(
            f"Model did not return a valid JSON object after retry: {retry_content!r}"
        ) from exc


SUM_TOOL = {
    "type": "function",
    "function": {
        "name": "sum_numbers",
        "description": "Sums a list of numbers. Use this to verify your item prices add up to the receipt subtotal/total before responding.",
        "parameters": {
            "type": "object",
            "properties": {
                "numbers": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "The numbers to sum",
                },
            },
            "required": ["numbers"],
        },
    },
}


def chat_json_with_tools(
    system_prompt: str, user_prompt: str, model: str | None = None
) -> dict:
    """Like chat_json but provides the LLM with a sum_numbers tool via
    Ollama's native /api/chat endpoint. Handles the tool-call loop: if the
    model calls sum_numbers, we compute the result and feed it back so it
    can verify its arithmetic before returning the final JSON."""
    model = model or config.OLLAMA_MODEL
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    max_tool_rounds = 5
    for _ in range(max_tool_rounds):
        resp = requests.post(
            f"{_OLLAMA_NATIVE_BASE_URL}/api/chat",
            json={
                "model": model,
                "messages": messages,
                "tools": [SUM_TOOL],
                "stream": False,
            },
            timeout=(5, 300),
        )
        resp.raise_for_status()
        data = resp.json()
        msg = data.get("message", {})

        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            content = msg.get("content", "")
            try:
                parsed = json.loads(_fix_json(content))
                if not isinstance(parsed, dict):
                    raise json.JSONDecodeError(
                        "expected object, got " + type(parsed).__name__, content, 0
                    )
                return parsed
            except json.JSONDecodeError:
                logger.warning("Tool-use chat returned non-JSON, retrying with stricter prompt")
                messages.append({"role": "assistant", "content": content})
                messages.append({
                    "role": "user",
                    "content": "That was not valid JSON. Return ONLY the JSON object requested.",
                })
                continue

        messages.append(msg)
        for tc in tool_calls:
            fn = tc.get("function", {})
            if fn.get("name") == "sum_numbers":
                numbers = fn.get("arguments", {}).get("numbers", [])
                result = sum(float(n) for n in numbers)
                messages.append({
                    "role": "tool",
                    "content": json.dumps({"sum": round(result, 2)}),
                })
                logger.info(f"LLM called sum_numbers({numbers}) = {result:.2f}")
            else:
                messages.append({
                    "role": "tool",
                    "content": json.dumps({"error": f"unknown tool: {fn.get('name')}"}),
                })

    raise LLMJSONError("Model exhausted tool-call rounds without returning JSON")


def set_keep_alive(duration: str = "1m", model: str | None = None) -> None:
    """Tells Ollama to keep the model loaded for `duration` (e.g. "1m").
    Uses the native /api/chat endpoint since keep_alive isn't reliably
    passed through the OpenAI-compatible endpoint."""
    model = model or config.OLLAMA_MODEL
    try:
        requests.post(
            f"{_OLLAMA_NATIVE_BASE_URL}/api/chat",
            json={"model": model, "messages": [], "keep_alive": duration},
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.warning(f"Failed to set keep_alive (non-fatal): {exc}")


def unload_model(model: str | None = None) -> None:
    """Forces Ollama to drop the model from RAM/VRAM immediately.

    Uses the native /api/chat endpoint with keep_alive=0, since that field's
    passthrough via the OpenAI-compatible endpoint isn't guaranteed. Call this
    once, after all LLM-using steps in the nightly batch are done.
    """
    model = model or config.OLLAMA_MODEL
    try:
        requests.post(
            f"{_OLLAMA_NATIVE_BASE_URL}/api/chat",
            json={"model": model, "messages": [], "keep_alive": 0},
            timeout=30,
        )
        logger.info(f"Requested unload of {model} from Ollama")
    except requests.RequestException as exc:
        logger.warning(f"Failed to request model unload (non-fatal): {exc}")
