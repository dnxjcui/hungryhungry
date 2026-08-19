import json
from unittest.mock import MagicMock, patch

import pytest

from hungryhungry import llm_client
from hungryhungry.llm_client import LLMJSONError


def _mock_openai_with_responses(*contents):
    """Builds a mock OpenAI client whose chat.completions.create returns each
    content string in `contents`, in order, on successive calls."""
    responses = []
    for content in contents:
        message = MagicMock()
        message.content = content
        choice = MagicMock()
        choice.message = message
        response = MagicMock()
        response.choices = [choice]
        responses.append(response)

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = responses
    return mock_client


def test_chat_json_parses_valid_json_on_first_try():
    mock_client = _mock_openai_with_responses('{"category": "Groceries"}')
    with patch.object(llm_client, "_client", return_value=mock_client):
        result = llm_client.chat_json("system", "user")

    assert result == {"category": "Groceries"}
    assert mock_client.chat.completions.create.call_count == 1


def test_chat_json_retries_once_on_malformed_json():
    mock_client = _mock_openai_with_responses(
        "not json at all", '{"category": "Dining"}'
    )
    with patch.object(llm_client, "_client", return_value=mock_client):
        result = llm_client.chat_json("system", "user")

    assert result == {"category": "Dining"}
    assert mock_client.chat.completions.create.call_count == 2


def test_chat_json_raises_after_failed_retry():
    mock_client = _mock_openai_with_responses("nope", "still not json")
    with patch.object(llm_client, "_client", return_value=mock_client):
        with pytest.raises(LLMJSONError):
            llm_client.chat_json("system", "user")


def test_chat_json_retries_when_model_returns_a_bare_json_array():
    """Real crash: a caller's prompt asks for a JSON OBJECT of a specific
    shape, but the model sometimes emits a valid JSON ARRAY instead (e.g.
    just the items list) - json.loads() happily parses that, and a caller
    doing response.get(...) on the result blew up with 'list' object has no
    attribute 'get'. A bare array must be treated like invalid JSON and
    retried, never handed back as if it were the requested shape."""
    mock_client = _mock_openai_with_responses(
        '[{"name": "Bananas", "price": 1.99}]', '{"items_pass1": [], "items_pass2": []}'
    )
    with patch.object(llm_client, "_client", return_value=mock_client):
        result = llm_client.chat_json("system", "user")

    assert result == {"items_pass1": [], "items_pass2": []}
    assert mock_client.chat.completions.create.call_count == 2


def test_chat_json_raises_if_retry_also_returns_a_bare_array():
    mock_client = _mock_openai_with_responses("[1, 2, 3]", "[4, 5, 6]")
    with patch.object(llm_client, "_client", return_value=mock_client):
        with pytest.raises(LLMJSONError):
            llm_client.chat_json("system", "user")


def test_unload_model_posts_keep_alive_zero():
    with patch("hungryhungry.llm_client.requests.post") as mock_post:
        llm_client.unload_model(model="qwen2.5:3b")

    mock_post.assert_called_once()
    _, kwargs = mock_post.call_args
    assert kwargs["json"]["keep_alive"] == 0
    assert kwargs["json"]["model"] == "qwen2.5:3b"


def test_unload_model_does_not_raise_on_connection_failure():
    import requests

    with patch(
        "hungryhungry.llm_client.requests.post",
        side_effect=requests.ConnectionError("down"),
    ):
        llm_client.unload_model()  # must not raise
