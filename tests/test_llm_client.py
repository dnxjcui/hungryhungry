import json
from unittest.mock import MagicMock, patch

import pytest

from hungryhungry import llm_client
from hungryhungry.llm_client import LLMJSONError


def _mock_native_response(content: str) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"message": {"content": content}}
    resp.raise_for_status = MagicMock()
    return resp


def test_chat_json_parses_valid_json_on_first_try():
    with patch("hungryhungry.llm_client.requests.post",
               return_value=_mock_native_response('{"category": "Groceries"}')) as mock_post:
        result = llm_client.chat_json("system", "user")

    assert result == {"category": "Groceries"}
    assert mock_post.call_count == 1


def test_chat_json_retries_once_on_malformed_json():
    responses = [
        _mock_native_response("not json at all"),
        _mock_native_response('{"category": "Dining"}'),
    ]
    with patch("hungryhungry.llm_client.requests.post", side_effect=responses) as mock_post:
        result = llm_client.chat_json("system", "user")

    assert result == {"category": "Dining"}
    assert mock_post.call_count == 2


def test_chat_json_raises_after_failed_retry():
    responses = [
        _mock_native_response("nope"),
        _mock_native_response("still not json"),
    ]
    with patch("hungryhungry.llm_client.requests.post", side_effect=responses):
        with pytest.raises(LLMJSONError):
            llm_client.chat_json("system", "user")


def test_chat_json_retries_when_model_returns_a_bare_json_array():
    responses = [
        _mock_native_response('[{"name": "Bananas", "price": 1.99}]'),
        _mock_native_response('{"items_pass1": [], "items_pass2": []}'),
    ]
    with patch("hungryhungry.llm_client.requests.post", side_effect=responses) as mock_post:
        result = llm_client.chat_json("system", "user")

    assert result == {"items_pass1": [], "items_pass2": []}
    assert mock_post.call_count == 2


def test_chat_json_raises_if_retry_also_returns_a_bare_array():
    responses = [
        _mock_native_response("[1, 2, 3]"),
        _mock_native_response("[4, 5, 6]"),
    ]
    with patch("hungryhungry.llm_client.requests.post", side_effect=responses):
        with pytest.raises(LLMJSONError):
            llm_client.chat_json("system", "user")


def test_chat_json_sends_think_false():
    with patch("hungryhungry.llm_client.requests.post",
               return_value=_mock_native_response('{"ok": true}')) as mock_post:
        llm_client.chat_json("system", "user")

    body = mock_post.call_args[1]["json"]
    assert body["think"] is False


def test_chat_json_passes_schema_as_format():
    schema = {"type": "object", "properties": {"x": {"type": "string"}}}
    with patch("hungryhungry.llm_client.requests.post",
               return_value=_mock_native_response('{"x": "hello"}')) as mock_post:
        result = llm_client.chat_json("system", "user", json_schema=schema)

    body = mock_post.call_args[1]["json"]
    assert body["format"] == schema
    assert result == {"x": "hello"}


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
