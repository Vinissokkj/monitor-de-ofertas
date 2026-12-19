"""db.get_conn thread-safe e db.claim_alert_hit."""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import config
import db
from text_utils import normalize


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "fresh.db"))
    db._conn = None
    yield
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def test_get_conn_concurrent_first_use_opens_one_connection(monkeypatch):
    opened = []
    real_connect = db.sqlite3.connect

    def slow_connect(*a, **k):
        conn = real_connect(*a, **k)
        opened.append(conn)
        time.sleep(0.05)  # alarga a janela da corrida
        return conn
    monkeypatch.setattr(db.sqlite3, "connect", slow_connect)

    n = 12
    barrier = threading.Barrier(n)
    results, errors = [], []

    def worker():
        try:
            barrier.wait()
            conn = db.get_conn()
            # a conexão publicada já tem o schema: consulta não falha com "no such table"
            with db._lock:  # mesma conexão compartilhada: serializa como o db.py faz
                conn_ok = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 0
            results.append((conn, conn_ok))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    assert len(opened) == 1
    assert len({id(c) for c, _ in results}) == 1 and all(ok for _, ok in results)


def _offer(title, price, msg_id):
    return db.insert_offer(chat_id=-1, chat_title="G", message_id=msg_id,
                           posted_at=datetime.now(timezone.utc), title=title,
                           title_norm=normalize(title), price=price, link=None, raw_text=title)


def test_claim_alert_hit():
    since = datetime.now(timezone.utc) - timedelta(hours=12)
    o1 = _offer("Console PS5", 2500.0, 1)
    o2 = _offer("Console PS5", 2500.0, 2)  # repost
    o3 = _offer("Console PS5", 2400.0, 3)  # outro preço
    t = normalize("Console PS5")
    assert db.claim_alert_hit(1, o1, t, 2500.0, since) is True
    assert db.claim_alert_hit(1, o1, t, 2500.0, since) is False  # mesma oferta
    assert db.claim_alert_hit(1, o2, t, 2500.0, since) is False  # repost recente
    assert db.claim_alert_hit(1, o3, t, 2400.0, since) is True
    assert db.claim_alert_hit(2, o2, t, 2500.0, since) is True   # outro alerta


def test_claim_alert_hit_is_atomic_across_threads():
    since = datetime.now(timezone.utc) - timedelta(hours=12)
    ids = [_offer("Console PS5", 2500.0, i) for i in range(1, 9)]
    t = normalize("Console PS5")
    barrier = threading.Barrier(len(ids))
    wins = []

    def worker(oid):
        barrier.wait()
        wins.append(db.claim_alert_hit(1, oid, t, 2500.0, since))

    threads = [threading.Thread(target=worker, args=(oid,)) for oid in ids]
    for th in threads:
        th.start()
    for th in threads:
        th.join(30)
    assert wins.count(True) == 1  # só um repost "ganha" o envio
