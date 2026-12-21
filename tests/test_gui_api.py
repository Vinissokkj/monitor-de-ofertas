"""APIs extras para a GUI: history.get_history_data, db.stats/suggest_titles,
alerts.create_alert."""
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from monitor import alerts, config, db
from monitor.history import get_history_data
from monitor.text_utils import normalize

NOW = datetime(2026, 11, 15, 15, 0, tzinfo=UTC)
_ids = count(1)


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db._conn = None
    yield
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def add(title, price, ago, chat_id=1, chat="Grupo"):
    db.insert_offer(chat_id, chat, next(_ids), NOW - ago, title, normalize(title),
                    price, None, title)


# ---------------------------------------------------------------- history
def test_history_data_windows_and_ordering():
    add("Air Fryer A", 300.0, timedelta(hours=2))
    add("Air Fryer B", 250.0, timedelta(days=3))
    add("Air Fryer C", 450.0, timedelta(days=20))
    add("Air Fryer D", 100.0, timedelta(days=40))   # fora dos 30 dias
    add("Liquidificador", 90.0, timedelta(hours=1))

    data = get_history_data("  air fryer ", now=NOW)
    assert data.query == "air fryer"
    assert [w.label for w in data.windows] == ["Últimas 24h", "Últimos 7 dias", "Últimos 30 dias"]
    assert [w.days for w in data.windows] == [1, 7, 30]
    assert [w.count for w in data.windows] == [1, 2, 3]

    w7 = data.windows[1]
    assert w7.min_price == 250.0 and w7.max_price == 300.0 and w7.avg_price == 275.0
    assert w7.last_price == 300.0
    assert w7.min_offer.title == "Air Fryer B" and w7.last_offer.title == "Air Fryer A"

    assert [o.title for o in data.offers] == ["Air Fryer C", "Air Fryer B", "Air Fryer A"]
    assert [o.price for o in data.cheapest] == [250.0, 300.0, 450.0]


def test_history_data_empty_window_and_no_results():
    add("Monitor LG", 999.0, timedelta(days=10))
    data = get_history_data("monitor", now=NOW)
    w24 = data.windows[0]
    assert w24.count == 0 and w24.min_price is None and w24.min_offer is None
    assert w24.last_offer is None and w24.avg_price is None and w24.last_price is None
    assert data.windows[2].count == 1

    empty = get_history_data("geladeira", now=NOW)
    assert len(empty.windows) == 3 and empty.offers == [] and empty.cheapest == []
    assert len(get_history_data("  ", now=NOW).windows) == 3


def test_history_cheapest_limited_to_ten():
    for i in range(15):
        add("Notebook X", 1000.0 + i, timedelta(days=i + 1))
    data = get_history_data("notebook", now=NOW)
    assert len(data.offers) == 15
    assert [o.price for o in data.cheapest] == [1000.0 + i for i in range(10)]


# ---------------------------------------------------------------- db
def test_stats():
    assert db.stats() == {"total_offers": 0, "groups": 0, "last_offer_at": None}
    add("A", 1.0, timedelta(days=2), chat_id=1)
    add("B", 2.0, timedelta(hours=1), chat_id=2)
    add("C", 3.0, timedelta(days=5), chat_id=2)
    s = db.stats()
    assert s["total_offers"] == 3 and s["groups"] == 2
    assert s["last_offer_at"] == NOW - timedelta(hours=1)


def test_suggest_titles():
    add("Air Fryer Mondial", 300.0, timedelta(days=3))
    add("Air Fryer Mondial", 290.0, timedelta(days=2))   # repetido: aparece uma vez
    add("Fritadeira Air Fryer Philips", 450.0, timedelta(hours=1))
    add("Liquidificador", 90.0, timedelta(hours=2))
    assert db.suggest_titles("AÍR fr") == ["Fritadeira Air Fryer Philips", "Air Fryer Mondial"]
    assert db.suggest_titles("air", limit=1) == ["Fritadeira Air Fryer Philips"]
    assert db.suggest_titles("a") == []
    assert db.suggest_titles("zz") == []


# ---------------------------------------------------------------- alerts
def test_create_alert():
    alert_id = alerts.create_alert("  iPhone 15  128GB ", 3500)
    [a] = db.list_alerts()
    assert a.id == alert_id and a.query == "iPhone 15 128GB"
    assert a.query_norm == "iphone 15 128gb" and a.target_price == 3500.0


@pytest.mark.parametrize("query,price", [("", 10), ("  !! ", 10), ("tv", 0), ("tv", -5),
                                         ("tv", float("nan")), ("tv", "abc"), ("tv", None)])
def test_create_alert_invalid(query, price):
    with pytest.raises(ValueError):
        alerts.create_alert(query, price)
    assert db.list_alerts() == []
