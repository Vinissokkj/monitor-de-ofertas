import asyncio
from types import SimpleNamespace

import pytest
from telethon.errors import FloodWaitError

import config
import db
import main


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db._conn = None
    main.BackfillState.done = False

    async def no_sleep(*_a, **_k):
        return None
    monkeypatch.setattr(main.asyncio, "sleep", no_sleep)
    yield
    main.BackfillState.done = False
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def dialog(name):
    return SimpleNamespace(name=name, id=hash(name), entity=name, is_group=True, is_channel=False)


class FakeClient:
    def __init__(self, dialogs):
        self._dialogs = dialogs

    async def iter_dialogs(self):
        for d in self._dialogs:
            yield d


# ---------------------------------------------------------------- backfill (fix 5)
def test_backfill_all_ok_commits_meta(monkeypatch):
    async def ok(client, d, cutoff):
        return 2
    monkeypatch.setattr(main, "backfill_dialog", ok)
    asyncio.run(main.run_backfill(FakeClient([dialog("A"), dialog("B")])))
    assert db.get_meta("backfill_done") and db.get_meta("last_seen")
    assert main.BackfillState.done is True


def test_backfill_dialog_error_does_not_commit_meta(monkeypatch, caplog):
    async def flaky(client, d, cutoff):
        if d.name == "B":
            raise RuntimeError("boom")
        return 1
    monkeypatch.setattr(main, "backfill_dialog", flaky)
    asyncio.run(main.run_backfill(FakeClient([dialog("A"), dialog("B"), dialog("C")])))
    assert db.get_meta("backfill_done") is None
    assert db.get_meta("last_seen") is None
    assert main.BackfillState.done is False
    assert "próxima inicialização" in caplog.text


def test_backfill_floodwait_exhausted_does_not_advance_last_seen(monkeypatch):
    db.set_meta("backfill_done", "2026-01-01T00:00:00+00:00")
    db.set_meta("last_seen", "2026-01-01T00:00:00+00:00")
    calls = []

    async def flood(client, d, cutoff):
        calls.append(d.name)
        raise FloodWaitError(None, capture=1)
    monkeypatch.setattr(main, "backfill_dialog", flood)
    asyncio.run(main.run_backfill(FakeClient([dialog("A")])))
    assert len(calls) == 3
    assert db.get_meta("last_seen") == "2026-01-01T00:00:00+00:00"
    assert main.BackfillState.done is False


def test_backfill_dialog_retrying_flag(monkeypatch):
    attempts = []

    async def flood_once(client, d, cutoff):
        attempts.append(1)
        if len(attempts) == 1:
            raise FloodWaitError(None, capture=1)
        return 5
    monkeypatch.setattr(main, "backfill_dialog", flood_once)
    assert asyncio.run(main.backfill_dialog_retrying(None, dialog("A"), None)) == (5, True)


# ---------------------------------------------------------------- comandos (fix 7)
def test_preco_with_newline(monkeypatch):
    seen = []
    monkeypatch.setattr(main, "price_history", lambda q: seen.append(q) or "ok")
    assert asyncio.run(main.build_reply("/preco\nair fryer")) == "ok"
    assert seen == ["air fryer"]
    assert "Uso" in asyncio.run(main.build_reply("/preco"))


# ---------------------------------------------------------------- sent_ids (fix 8)
def test_sent_ids_bounded():
    bot = main.SavedMessagesBot()
    for i in range(main.SavedMessagesBot.MAX_SENT_IDS + 100):
        bot.remember_sent(i)
    assert len(bot.sent_ids) == main.SavedMessagesBot.MAX_SENT_IDS
    assert 0 not in bot.sent_ids and (main.SavedMessagesBot.MAX_SENT_IDS + 99) in bot.sent_ids


# ---------------------------------------------------------------- telefone
@pytest.mark.parametrize("value, expected", [
    ("+55 (21) 99999-9999", "+5521999999999"),
    ("+5521999999999", "+5521999999999"),
    ("21999999999", "+5521999999999"),        # sem DDI: assume Brasil
    ("(21) 9999-9999", "+552199999999"),      # fixo, 10 dígitos
    ("55999999999", "+5555999999999"),        # DDD 55 (RS) sem DDI
    ("021999999999", "+5521999999999"),       # 0 de operadora + DDD
    ("5521999999999", "+5521999999999"),      # já tem o 55 (sem '+')
    ("005521999999999", "+5521999999999"),    # prefixo internacional 00
    ("+1 212 555 1234", "+12125551234"),
    ("999999999", None),
    ("+123", None),
    ("1234567890123456", None),
    ("123456:AAH-token", None),
    ("", None),
])
def test_normalize_phone(value, expected):
    assert main.normalize_phone(value) == expected


# ---------------------------------------------------------------- cliente / log
def test_client_kwargs_reconnect_forever():
    assert main.CLIENT_KWARGS["connection_retries"] is None
    assert main.CLIENT_KWARGS["retry_delay"] == 5
    assert main.CLIENT_KWARGS["auto_reconnect"] is True


@pytest.fixture
def basic_config(monkeypatch):
    """Captura os handlers passados a logging.basicConfig (sem mexer no logger raiz,
    que o pytest usa) e fecha-os no fim."""
    import logging
    captured: list = []
    monkeypatch.setattr(logging, "basicConfig",
                        lambda **kw: captured.extend(kw.get("handlers") or []))
    yield captured
    for h in captured:
        h.close()


def test_setup_logging_uses_rotating_file(tmp_path, monkeypatch, basic_config):
    import logging.handlers
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    main.setup_logging()
    files = [h for h in basic_config if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(files) == 1
    assert files[0].maxBytes == 2 * 1024 * 1024 and files[0].backupCount == 3
    assert files[0].baseFilename == str(tmp_path / "bot.log")


def test_setup_logging_survives_unwritable_log(tmp_path, monkeypatch, basic_config):
    import logging
    monkeypatch.setattr(config, "BASE_DIR", tmp_path / "nao_existe")  # open() falha
    main.setup_logging()  # não levanta
    assert basic_config and not any(isinstance(h, logging.FileHandler) for h in basic_config)
    assert any(type(h) is logging.StreamHandler for h in basic_config)
