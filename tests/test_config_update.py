from pathlib import Path

import pytest
from dotenv import dotenv_values

import config

ENV = (
    "# comentário do topo\r\n"
    "TELEGRAM_API_ID=123\r\n"
    "\r\n"
    "# token do bot\r\n"
    "TELEGRAM_BOT_TOKEN=\r\n"
    "# DB_PATH=C:\\Bot\\ofertas.db\r\n"
    "OUTRA=valor\r\n"
)


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(config, "ENV_PATH", path)
    for key in config.EDITABLE_KEYS:
        monkeypatch.setattr(config, key, getattr(config, key))
        monkeypatch.delenv(key, raising=False)
    return path


def test_update_preserves_comments_and_appends(env_file):
    env_file.write_text(ENV, encoding="utf-8", newline="")
    config.update({"TELEGRAM_API_ID": "987", "TELEGRAM_BOT_TOKEN": "1:abc",
                   "BACKFILL_DAYS": "15", "TWILIO_AUTH_TOKEN": "tok #x"})
    text = env_file.read_bytes().decode("utf-8")
    lines = text.splitlines()
    assert lines[0] == "# comentário do topo"
    assert lines[1] == "TELEGRAM_API_ID=987"
    assert lines[2] == ""
    assert lines[3] == "# token do bot"
    assert lines[4] == "TELEGRAM_BOT_TOKEN=1:abc"
    assert lines[5] == "# DB_PATH=C:\\Bot\\ofertas.db"
    assert lines[6] == "OUTRA=valor"
    assert lines[7:] == ["BACKFILL_DAYS=15", 'TWILIO_AUTH_TOKEN="tok #x"']
    assert text.count("\r\n") == len(lines)  # mantém o estilo de quebra de linha

    parsed = dotenv_values(env_file, interpolate=False)
    assert parsed["TWILIO_AUTH_TOKEN"] == "tok #x"
    assert parsed["TELEGRAM_BOT_TOKEN"] == "1:abc"
    assert parsed["OUTRA"] == "valor"


def test_update_sets_attributes_with_types(env_file):
    config.update({"TELEGRAM_API_ID": " 42 ", "TELEGRAM_API_HASH": "abc",
                   "BACKFILL_DAYS": "7", "NOTIFY_BACKEND": "CallMeBot"})
    assert config.TELEGRAM_API_ID == 42 and isinstance(config.TELEGRAM_API_ID, int)
    assert config.BACKFILL_DAYS == 7
    assert config.NOTIFY_BACKEND == "callmebot"
    assert config.is_telegram_configured()
    values = config.current_values()
    assert set(values) == set(config.EDITABLE_KEYS)
    assert values["TELEGRAM_API_ID"] == "42" and values["BACKFILL_DAYS"] == "7"

    config.update({"TELEGRAM_API_ID": "", "BACKFILL_DAYS": "", "NOTIFY_BACKEND": ""})
    assert config.TELEGRAM_API_ID == 0 and config.BACKFILL_DAYS == 30
    assert config.NOTIFY_BACKEND == "telegram"
    assert not config.is_telegram_configured()
    assert config.current_values()["TELEGRAM_API_ID"] == ""


def test_update_creates_env_when_missing(env_file):
    assert not env_file.exists()
    config.update({"TELEGRAM_API_HASH": "xyz"})
    assert env_file.read_bytes().decode("utf-8") == "TELEGRAM_API_HASH=xyz\n"
    assert config.TELEGRAM_API_HASH == "xyz"


def test_update_appends_after_last_line_without_newline(env_file):
    env_file.write_text("A=1", encoding="utf-8")
    config.update({"WHATSAPP_PHONE": "+5521999999999"})
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "A=1", "WHATSAPP_PHONE=+5521999999999"]


@pytest.mark.parametrize("values", [
    {"TELEGRAM_API_HASH": "a\nb"},
    {"TELEGRAM_API_HASH": "a\rb"},
    {"TELEGRAM_API_ID": "abc"},
    {"BACKFILL_DAYS": "0"},
    {"DB_PATH": "x.db"},
])
def test_update_rejects_invalid_without_writing(env_file, values):
    env_file.write_text("TELEGRAM_API_HASH=old\n", encoding="utf-8")
    before = config.TELEGRAM_API_HASH
    with pytest.raises(ValueError):
        config.update(values)
    assert env_file.read_text(encoding="utf-8") == "TELEGRAM_API_HASH=old\n"
    assert config.TELEGRAM_API_HASH == before


def test_base_dir_paths():
    assert config.ENV_PATH == config.BASE_DIR / ".env"


# ---------------------------------------------------------------- sem interpolação ${X}
def test_secret_with_dollar_brace_round_trips(env_file, monkeypatch):
    token = "123:AA${X}bb$HOME${}z"
    monkeypatch.setenv("X", "EXPANDIDO")
    # registra no monkeypatch para o teardown limpar o que update()/load_env gravarem
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "")
    config.update({"TELEGRAM_BOT_TOKEN": token, "TWILIO_AUTH_TOKEN": "${X}"})
    assert config.TELEGRAM_BOT_TOKEN == token
    # recarrega do arquivo como na inicialização
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    config.load_env(env_file)
    import os
    assert os.environ["TELEGRAM_BOT_TOKEN"] == token
    assert os.environ["TWILIO_AUTH_TOKEN"] == "${X}"
    assert dotenv_values(env_file, interpolate=False)["TELEGRAM_BOT_TOKEN"] == token


# ---------------------------------------------------------------- pasta de dados
def test_resolve_base_dir_source_mode(tmp_path):
    src = tmp_path / "config.py"
    assert config.resolve_base_dir(False, "ignored.exe", str(src)) == tmp_path


def test_resolve_base_dir_frozen_writable(tmp_path):
    exe = tmp_path / "MonitorDeOfertas.exe"
    assert config.resolve_base_dir(True, str(exe), "x") == tmp_path
    assert list(tmp_path.iterdir()) == []  # arquivo de teste foi apagado


def test_resolve_base_dir_frozen_not_writable_falls_back(tmp_path, monkeypatch):
    exe_dir = tmp_path / "ProgramFiles"
    exe_dir.mkdir()
    local = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(config, "is_writable_dir", lambda p: Path(p) != exe_dir)
    base = config.resolve_base_dir(True, str(exe_dir / "MonitorDeOfertas.exe"), "x")
    assert base == local / "MonitorDeOfertas" and base.is_dir()


def test_is_writable_dir(tmp_path):
    assert config.is_writable_dir(tmp_path)
    assert not config.is_writable_dir(tmp_path / "nao_existe")
