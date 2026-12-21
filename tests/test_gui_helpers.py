"""Funções puras da GUI: formatação, preço digitado, dados do gráfico, tabela, log."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from monitor.gui import helpers
from monitor.gui.settings_tab import validate


@dataclass
class O:
    posted_at: datetime
    price: float
    title: str = "Air Fryer Mondial"
    chat_title: str = "Grupo"
    link: str | None = "https://x.y/1"


@dataclass
class W:
    label: str
    count: int
    min_price: float | None
    avg_price: float | None
    max_price: float | None
    last_price: float | None
    min_offer: object = None
    days: float = 1
    last_offer: object = None


def utc(y, m, d, h=12, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=UTC)


def test_fmt_money():
    assert helpers.fmt_money(None) == "—"
    assert helpers.fmt_money(1234.5) == "R$ 1.234,50"
    assert helpers.fmt_money(0.99) == "R$ 0,99"


def test_fmt_datetime_converts_to_sao_paulo():
    assert helpers.fmt_datetime(utc(2026, 11, 15, 2, 30)) == "14/11/2026 23:30"
    naive = datetime(2026, 11, 15, 12, 0)  # sem fuso = UTC
    assert helpers.fmt_datetime(naive) == "15/11/2026 09:00"
    assert helpers.fmt_datetime(None) == "—"


def fake_parser(token):
    # imita alerts.parse_price: não aceita espaços
    if " " in token:
        return None
    t = token.lower().removeprefix("r$").replace(".", "").replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if v > 0 else None


@pytest.mark.parametrize("text,expected", [
    ("R$ 299,90", 299.9), (" 3.500 ", 3500.0), ("3.499,90", 3499.9), ("", None),
    ("   ", None), ("abc", None),
])
def test_parse_price_input(text, expected):
    assert helpers.parse_price_input(text, fake_parser) == expected


def test_parse_price_input_with_real_parser():
    alerts = pytest.importorskip("monitor.alerts")
    assert helpers.parse_price_input("R$ 3.499,90", alerts.parse_price) == 3499.9
    assert helpers.parse_price_input("299", alerts.parse_price) == 299.0
    assert helpers.parse_price_input("zero", alerts.parse_price) is None


def test_price_to_input():
    assert helpers.price_to_input(1234.5) == "1234,50"
    assert helpers.price_to_input(None) == ""


def test_card_values_with_and_without_data():
    empty = helpers.card_values(W("Últimas 24h", 0, None, None, None, None))
    assert empty.min_price == empty.avg_price == empty.last_price == "—"
    assert empty.count == "nenhuma oferta"
    mo = O(utc(2026, 11, 15, 15, 0), 199.9, chat_title="Promos")
    full = helpers.card_values(W("Últimos 7 dias", 3, 199.9, 250.0, 300.0, 210.0, mo))
    assert full.min_price == "R$ 199,90"
    assert full.count == "3 ofertas"
    assert full.min_where == "Promos · 15/11 12:00"
    assert helpers.card_values(W("x", 1, 1.0, 1.0, 1.0, 1.0)).count == "1 oferta"


def test_daily_minimum_groups_by_local_day():
    offers = [
        O(utc(2026, 11, 10, 12), 300),
        O(utc(2026, 11, 10, 20), 250),
        # 02:00 UTC do dia 11 = 23:00 do dia 10 em São Paulo
        O(utc(2026, 11, 11, 2), 240),
        O(utc(2026, 11, 11, 15), 280),
        O(utc(2026, 11, 12, 15), 260),
    ]
    days = helpers.daily_minimum(offers)
    assert [(d.day, p) for d, p in days] == [(10, 240), (11, 280), (12, 260)]


def test_build_chart_data():
    now = utc(2026, 11, 15)
    offers = [O(now - timedelta(days=i), p) for i, p in enumerate([300, 200, 250, 200])]
    data = helpers.build_chart_data(offers)
    assert not data.empty
    assert data.times == sorted(data.times)
    assert data.average == pytest.approx(237.5)
    # empate no menor preço -> o mais recente
    assert data.lowest[1] == 200
    assert data.lowest[0] == helpers.to_local(now - timedelta(days=1))
    assert len(data.daily) == 4
    assert all(t.hour == 12 for t, _ in data.daily)


def test_build_chart_data_empty():
    data = helpers.build_chart_data([])
    assert data.empty and data.lowest is None and data.average is None and data.daily == []


def test_offer_rows_newest_first_and_clean_title():
    rows = helpers.offer_rows([
        O(utc(2026, 11, 1), 10, title="a\n b"), O(utc(2026, 11, 3), 30, link=None),
        O(utc(2026, 11, 2), 20)])
    assert [r.sort_price for r in rows] == [30, 20, 10]
    assert rows[0].link == ""
    assert rows[-1].title == "a b"
    assert rows[0].price == "R$ 30,00"


def test_state_and_stats_text():
    assert helpers.state_text("conectado") == "Conectado"
    assert helpers.state_text("sincronizando", "grupo 3/25") == "Sincronizando — grupo 3/25"
    assert helpers.state_text("desconhecido") == "desconhecido"
    assert helpers.stats_text(None) == "Sem dados ainda"
    txt = helpers.stats_text({"total_offers": 12345, "groups": 1,
                              "last_offer_at": utc(2026, 11, 15, 15)})
    assert txt == "12.345 ofertas · 1 grupo · última: 15/11/2026 12:00"
    assert "última: —" in helpers.stats_text({"total_offers": 0, "groups": 0,
                                               "last_offer_at": None})


def test_log_buffer_keeps_last_lines():
    buf = helpers.LogBuffer(maxlen=3)
    for i in range(5):
        buf.add(f"linha {i}")
    assert buf.lines == ["linha 2", "linha 3", "linha 4"]
    buf.add("a\nb")
    assert buf.text() == "linha 4\na\nb"
    assert len(buf) == 3


@pytest.mark.parametrize("values,ok", [
    ({"TELEGRAM_API_ID": "123", "BACKFILL_DAYS": "30", "NOTIFY_BACKEND": "telegram"}, True),
    ({"TELEGRAM_API_ID": ""}, True),
    ({"TELEGRAM_API_ID": "12a"}, False),
    ({"BACKFILL_DAYS": "0"}, False),
    ({"BACKFILL_DAYS": "x"}, False),
    ({"NOTIFY_BACKEND": "sms"}, False),
])
def test_settings_validate(values, ok):
    assert (validate(values) is None) is ok
