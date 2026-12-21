"""Busca por search_norm, tabela messages, migração (reparse) e diagnóstico do backfill."""
import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from monitor import config, db, main
from monitor import parser as offer_parser
from monitor.history import get_history_data
from monitor.text_utils import normalize

NOW = datetime(2026, 11, 15, 15, 0, tzinfo=UTC)

S25_HOOK = (
    "ESSE ACHADO TÁ VALENDO MUITO 📱\n"
    "nem que seja de você pra você\n\n"
    "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM\n\n"
    "💵 R$ 4.498 no Pix\n"
    "🎟️ Resgate o cupom: INFLU300\n"
    "👉 https://magazineluiza.onelink.me/abc"
)

OLD_SCHEMA = """
CREATE TABLE offers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, chat_title TEXT NOT NULL,
    message_id INTEGER NOT NULL, posted_at TEXT NOT NULL, title TEXT NOT NULL,
    title_norm TEXT NOT NULL, price REAL NOT NULL, link TEXT, raw_text TEXT NOT NULL,
    UNIQUE(chat_id, message_id, price, title_norm));
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db._conn = None
    yield
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def _old_db(path, rows, meta=()):
    """Banco no formato antigo (sem search_norm / messages / schema_version)."""
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    for chat_id, msg_id, title, price, raw in rows:
        conn.execute(
            "INSERT INTO offers (chat_id, chat_title, message_id, posted_at, title, title_norm,"
            " price, link, raw_text) VALUES (?,?,?,?,?,?,?,?,?)",
            (chat_id, "grupo de teste", msg_id, (NOW - timedelta(hours=1)).isoformat(), title,
             normalize(title), price, None, raw))
    conn.executemany("INSERT INTO meta VALUES (?,?)", meta)
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- busca
def test_search_matches_message_text_not_only_title():
    db.insert_offer(1, "G", 1, NOW - timedelta(hours=1), "ESSE ACHADO TÁ VALENDO MUITO",
                    normalize("ESSE ACHADO TÁ VALENDO MUITO"), 4498.0, None, S25_HOOK)
    db.insert_offer(1, "G", 2, NOW - timedelta(hours=2), "Capinha S250", "capinha s250",
                    10.0, None, "Capinha S250 R$ 10")
    data = get_history_data("s25 ultra", now=NOW)
    assert [o.price for o in data.offers] == [4498.0]
    assert db.suggest_titles("galaxy s25") == ["ESSE ACHADO TÁ VALENDO MUITO"]


def test_search_multi_offer_message_uses_only_title():
    raw = ("📱 iPhone 15 128GB\n💰 R$ 4.999\n🔗 https://a.co/i\n\n"
           "🎧 AirPods Pro 2ª geração\n💰 R$ 1.499\n🔗 https://a.co/a")
    offers = offer_parser.extract_offers(raw)
    assert len(offers) == 2
    for o in offers:
        db.insert_offer(1, "G", 10, NOW, o.title, normalize(o.title), o.price, o.link, raw,
                        search_norm=db.build_search_norm(o.title, raw, multi=True))
    assert [o.price for o in db.search_offers(["airpods"], NOW - timedelta(days=1))] == [1499.0]


def test_suggest_titles_limit_50_distinct_most_recent():
    for i in range(60):
        title = f"Fone Bluetooth Modelo {i}"
        db.insert_offer(1, "G", i + 1, NOW - timedelta(minutes=i), title, normalize(title),
                        100.0, None, title)
    # repost do mesmo título não duplica a sugestão
    db.insert_offer(2, "H", 1, NOW - timedelta(days=2), "Fone Bluetooth Modelo 0",
                    normalize("Fone Bluetooth Modelo 0"), 90.0, None, "x")
    got = db.suggest_titles("fone blue", limit=50)
    assert len(got) == 50 and len(set(got)) == 50
    assert got[:3] == ["Fone Bluetooth Modelo 0", "Fone Bluetooth Modelo 1",
                       "Fone Bluetooth Modelo 2"]


# ---------------------------------------------------------------- migração
def test_migration_reparses_titles_and_resets_backfill(tmp_path):
    path = config.DB_PATH
    _old_db(path, [
        (1, 1, "ESSE ACHADO TÁ VALENDO MUITO", 4498.0, S25_HOOK),
        (1, 2, "Mouse Logitech G203", 99.0, "Mouse Logitech G203 R$ 99"),
        (1, 3, "Título antigo", 50.0, "Produto Qualquer Legal R$ 77"),  # preço não bate
    ], meta=[("backfill_done", "2026-11-01T00:00:00+00:00"),
             ("last_seen", "2026-11-14T00:00:00+00:00")])
    conn = db.get_conn()
    titles = {r["message_id"]: (r["title"], r["search_norm"])
              for r in conn.execute("SELECT * FROM offers")}
    assert titles[1][0] == "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM"
    assert "galaxy s25 ultra" in titles[1][1]
    assert titles[2][0] == "Mouse Logitech G203"
    assert titles[3][0] == "Título antigo"          # nunca troca se o preço não bate
    assert conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 3  # nada apagado
    assert db.get_meta("backfill_done") is None       # próximo backfill relê a janela
    assert db.get_meta("last_seen") is not None
    assert db.get_meta("schema_version") == str(db.SCHEMA_VERSION)
    assert db.get_meta("parser_version") == str(offer_parser.PARSER_VERSION)
    assert [o.price for o in db.search_offers(["s25"], NOW - timedelta(days=1))] == [4498.0]


def test_migration_is_idempotent(monkeypatch):
    _old_db(config.DB_PATH, [(1, 1, "ESSE ACHADO TÁ VALENDO MUITO", 4498.0, S25_HOOK)])
    db.get_conn()
    db.set_meta("backfill_done", "2026-11-15T00:00:00+00:00")  # backfill rodou depois
    db._conn.close()
    db._conn = None
    calls = []
    monkeypatch.setattr(db, "reparse_offers", lambda conn: calls.append(1) or {})
    db.get_conn()
    assert calls == []                                  # nada a refazer
    assert db.get_meta("backfill_done") == "2026-11-15T00:00:00+00:00"


def test_migration_failure_rolls_back_and_retries(monkeypatch):
    _old_db(config.DB_PATH, [(1, 1, "ESSE ACHADO TÁ VALENDO MUITO", 4498.0, S25_HOOK)],
            meta=[("backfill_done", "2026-11-01T00:00:00+00:00")])

    def boom(conn):
        conn.execute("UPDATE offers SET title = 'parcial'")
        raise RuntimeError("interrompido")
    monkeypatch.setattr(db, "reparse_offers", boom)
    db.get_conn()  # não levanta: o app segue com os dados antigos
    assert db.get_meta("schema_version") is None
    assert db.get_meta("backfill_done") == "2026-11-01T00:00:00+00:00"
    assert db.recent_offers(5)[0].title == "ESSE ACHADO TÁ VALENDO MUITO"
    # busca continua funcionando (search_norm NULL -> title_norm)
    assert len(db.search_offers(["achado"], NOW - timedelta(days=1))) == 1


# ---------------------------------------------------------------- messages / backfill
def _msg(msg_id, text, chat_id=-100):
    return SimpleNamespace(raw_text=text, chat_id=chat_id, id=msg_id, date=NOW,
                           entities=None, reply_markup=None)


def test_process_message_stores_every_text_message():
    asyncio.run(main.process_message(_msg(1, S25_HOOK), "grupo de teste", live=False))
    asyncio.run(main.process_message(_msg(2, "Bom dia, grupo!"), "grupo de teste", live=False))
    asyncio.run(main.process_message(_msg(3, ""), "grupo de teste", live=False))  # só foto: ignora
    stats = db.message_stats()
    assert stats == [{"chat_id": -100, "chat_title": "grupo de teste", "messages": 2,
                      "with_offers": 1, "without_offers": 1}]
    samples = db.unparsed_samples(limit=5)
    assert [m.text for m in samples] == ["Bom dia, grupo!"]
    assert db.unparsed_samples(chat_id=-999) == []
    assert db.unparsed_samples(price_hint_only=True) == []
    offer = db.recent_offers(1)[0]
    assert offer.title == "Samsung Galaxy S25 Ultra 5G 256GB 12GB RAM"


def test_backfill_dialog_logs_group_summary(caplog):
    msgs = [_msg(1, S25_HOOK), _msg(2, "Bom dia"), _msg(3, "")]

    class Client:
        async def iter_messages(self, entity, **kw):
            for m in msgs:
                yield m

    d = SimpleNamespace(entity="grupo de teste", id=1, name="grupo de teste")
    import logging
    caplog.set_level(logging.INFO, logger="monitor.main")
    new = asyncio.run(main.backfill_dialog(Client(), d, NOW - timedelta(days=1)))
    assert new == 1
    assert "3 mensagens lidas (2 com texto), 1 ofertas (1 sem preço reconhecido)" in caplog.text
