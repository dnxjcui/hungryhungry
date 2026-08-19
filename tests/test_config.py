from hungryhungry import config


def test_backup_env_file_copies_current_contents(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    env_path.write_text("PLAID_ACCESS_TOKEN_CHASE=abc123\n")
    monkeypatch.setattr(config, "ENV_PATH", env_path)

    backup_path = config.backup_env_file()

    assert backup_path is not None
    assert backup_path.exists()
    assert backup_path.read_text() == "PLAID_ACCESS_TOKEN_CHASE=abc123\n"
    assert backup_path != env_path


def test_backup_env_file_returns_none_when_no_env_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ENV_PATH", tmp_path / "does_not_exist.env")

    assert config.backup_env_file() is None


def test_backup_env_file_creates_a_new_file_each_call(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    env_path.write_text("A=1\n")
    monkeypatch.setattr(config, "ENV_PATH", env_path)

    first = config.backup_env_file()
    env_path.write_text("A=2\n")
    second = config.backup_env_file()

    assert first != second  # microsecond-precision timestamp, no sleep needed
    assert first.read_text() == "A=1\n"
    assert second.read_text() == "A=2\n"
