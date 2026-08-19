from hungryhungry import config, ipc


def test_request_and_consume_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "IPC_DIR", tmp_path / "ipc")

    ipc.request_open_link("bank")
    ipc.request_open_link("brokerage")

    kinds = ipc.consume_pending_link_requests()

    assert sorted(kinds) == ["bank", "brokerage"]


def test_consume_clears_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "IPC_DIR", tmp_path / "ipc")
    ipc.request_open_link("bank")

    first = ipc.consume_pending_link_requests()
    second = ipc.consume_pending_link_requests()

    assert first == ["bank"]
    assert second == []


def test_consume_with_no_requests_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "IPC_DIR", tmp_path / "ipc_never_created")

    assert ipc.consume_pending_link_requests() == []
