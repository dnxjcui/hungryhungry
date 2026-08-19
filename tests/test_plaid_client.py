"""Unlike test_sync_plaid.py (which mocks the whole plaid_client module),
these tests mock only the PlaidApi network call, leaving the real Plaid SDK
request objects (TransactionsSyncRequest, LinkTokenCreateRequest, ...) to
actually construct. That's the layer that broke in production: the SDK
rejects an explicitly-passed cursor=None, which only a real construction
call - not a fully-mocked one - can catch. See docs/decisions.md."""

from unittest.mock import MagicMock

from hungryhungry import plaid_client


def _mock_sync_response(next_cursor: str, has_more: bool = False) -> MagicMock:
    response = MagicMock()
    response.added = []
    response.modified = []
    response.removed = []
    response.next_cursor = next_cursor
    response.has_more = has_more
    return response


def test_sync_transactions_first_sync_omits_cursor_kwarg():
    mock_client = MagicMock()
    mock_client.transactions_sync.return_value = _mock_sync_response("cursor-1")

    result = plaid_client.sync_transactions(mock_client, "fake-token", None)

    assert result["next_cursor"] == "cursor-1"
    request = mock_client.transactions_sync.call_args[0][0]
    assert not hasattr(request, "cursor") or "cursor" not in request.to_dict()


def test_sync_transactions_subsequent_sync_includes_cursor():
    mock_client = MagicMock()
    mock_client.transactions_sync.return_value = _mock_sync_response("cursor-2")

    result = plaid_client.sync_transactions(mock_client, "fake-token", "cursor-1")

    assert result["next_cursor"] == "cursor-2"
    request = mock_client.transactions_sync.call_args[0][0]
    assert request.to_dict()["cursor"] == "cursor-1"


def test_create_link_token_without_redirect_uri():
    mock_client = MagicMock()
    mock_client.link_token_create.return_value = MagicMock(link_token="link-abc")

    token = plaid_client.create_link_token(mock_client, "user-1", [])

    assert token == "link-abc"
    request = mock_client.link_token_create.call_args[0][0]
    assert "redirect_uri" not in request.to_dict()


def test_create_link_token_with_redirect_uri():
    mock_client = MagicMock()
    mock_client.link_token_create.return_value = MagicMock(link_token="link-abc")

    plaid_client.create_link_token(mock_client, "user-1", [], redirect_uri="https://localhost:8765/link")

    request = mock_client.link_token_create.call_args[0][0]
    assert request.to_dict()["redirect_uri"] == "https://localhost:8765/link"
