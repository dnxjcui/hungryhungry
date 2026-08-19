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
