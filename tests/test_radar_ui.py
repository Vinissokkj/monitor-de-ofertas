"""Testes unitários e de widgets para o Radar de Preços."""
from __future__ import annotations

import gc
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import db  # noqa: E402
from gui.backend import RealBackend  # noqa: E402
from gui.helpers import (  # noqa: E402
    classify_offer_badges,
    compute_discount_pct,
    compute_radar_kpis,
    filter_offers,
    fmt_discount,
    sort_offers,
)

ctk = pytest.importorskip("customtkinter")


def _tk_available() -> bool:
    try:
        import tkinter
        r = tkinter.Tk()
        r.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False


@dataclass
class _Offer:
    posted_at: datetime
    price: float
    title: str = "Air Fryer Mondial 4L"
    chat_title: str = "Promos"
    link: str | None = "https://example.com/item"


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "radar_test.db"))
    db._conn = None
    yield
    if db._conn is not None:
        db._conn.close()
    db._conn = None


@pytest.fixture
def tk_root():
    if not _tk_available():
        pytest.skip("Tk indisponível")
    root = ctk.CTk()
    root.withdraw()
    yield root
    try:
        root.update_idletasks()
        root.destroy()
    except Exception:  # noqa: BLE001
        pass
    gc.collect()


# ------------------------------------------------------------------ gui/helpers.py
def test_compute_discount_pct_and_fmt():
    assert compute_discount_pct(75.0, 100.0) == 25.0
    assert compute_discount_pct(100.0, 100.0) is None
    assert compute_discount_pct(120.0, 100.0) is None
    assert compute_discount_pct(50.0, None) is None
    assert compute_discount_pct(0.0, 100.0) is None
    assert fmt_discount(25.4) == "-25%"
    assert fmt_discount(None) == ""
    assert fmt_discount(0.0) == ""


def test_classify_offer_badges():
    badges_big = classify_offer_badges(700.0, avg_price=1000.0, min_price=700.0, target_price=750.0)
    texts = {b.text: b.kind for b in badges_big}
    assert texts["-30%"] == "success"
    assert texts["Menor Histórico"] == "info"
    assert texts["Abaixo do Alvo"] == "success"

    badges_small = classify_offer_badges(900.0, avg_price=1000.0, min_price=800.0, target_price=850.0)
    assert [(b.text, b.kind) for b in badges_small] == [("-10%", "warning")]

    assert classify_offer_badges(1000.0, avg_price=1000.0) == []


def test_compute_radar_kpis_empty_and_populated():
    empty_kpis = compute_radar_kpis([])
    assert len(empty_kpis) == 4
    assert [k.label for k in empty_kpis] == [
        "Total de Ofertas",
        "Em Oferta",
        "Menor Preço Histórico",
        "Desconto Médio",
    ]
    assert empty_kpis[0].value == "0"
    assert empty_kpis[2].value == "—"
    assert empty_kpis[3].value == "—"

    now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    offers = [
        _Offer(now - timedelta(hours=3), 1000.0, chat_title="Grupo A"),
        _Offer(now - timedelta(hours=2), 1000.0, chat_title="Grupo B"),
        _Offer(now - timedelta(hours=1), 700.0, chat_title="Grupo A"),
    ]
    kpis = compute_radar_kpis(offers, total_all=10, avg_ref_price=1000.0, target_price=750.0)
    assert kpis[0].value == "10"
    assert "3 ofertas no filtro · 2 grupos" in kpis[0].subtitle
    assert kpis[1].value == "1"
    assert "700,00" in kpis[2].value
    assert kpis[3].value == "-30%"


def test_filter_and_sort_offers():
    now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    o_high = _Offer(now - timedelta(minutes=10), 1000.0, title="High")
    o_mid = _Offer(now - timedelta(minutes=20), 850.0, title="Mid")
    o_low = _Offer(now - timedelta(minutes=30), 700.0, title="Low")
    offers = [o_mid, o_low, o_high]

    assert len(filter_offers(offers, mode="all")) == 3
    on_sale = filter_offers(offers, mode="on_sale", avg_price=1000.0, discount_threshold_pct=15.0)
    assert [o.title for o in on_sale] == ["Mid", "Low"]

    lowest = filter_offers(offers, mode="lowest", min_price=700.0)
    assert [o.title for o in lowest] == ["Low"]

    below_target = filter_offers(offers, mode="below_target", target_price=800.0)
    assert [o.title for o in below_target] == ["Low"]

    by_recent = sort_offers(offers, by="recent")
    assert [o.title for o in by_recent] == ["High", "Mid", "Low"]

    by_price = sort_offers(offers, by="price_asc")
    assert [o.title for o in by_price] == ["Low", "Mid", "High"]

    by_discount = sort_offers(offers, by="discount_desc", avg_price=1000.0)
    assert [o.title for o in by_discount] == ["Low", "Mid", "High"]


# ------------------------------------------------------------------ db.py & RealBackend
def test_db_manual_offer_and_recent_offers(temp_db):
    id1 = db.insert_manual_offer("Monitor LG 27", 999.90, link="https://loja.com/1")
    id2 = db.insert_manual_offer("Monitor LG 27", 899.90, chat_title="Kabum")
    assert id1 > 0
    assert id2 > id1

    with pytest.raises(ValueError):
        db.insert_manual_offer("   ", 100.0)
    with pytest.raises(ValueError):
        db.insert_manual_offer("Mouse", -10.0)

    recent = db.recent_offers(limit=10)
    assert len(recent) == 2
    assert recent[0].id == id2
    assert recent[0].chat_id == 0
    assert recent[0].chat_title == "Kabum"
    assert recent[1].chat_title == "Manual"


def test_real_backend_record_price_and_recent_offers(temp_db):
    backend = RealBackend()
    oid1 = backend.record_price("SSD NVMe 1TB", "R$ 349,90", store="Amazon", link="https://a.com")
    oid2 = backend.record_price("SSD NVMe 1TB", 329.0, store="")
    assert oid1 > 0
    assert oid2 > oid1

    offers = backend.recent_offers(limit=10, days=7)
    assert len(offers) == 2
    assert offers[0].price == 329.0
    assert offers[0].chat_title == "Manual"
    assert offers[1].price == 349.90
    assert offers[1].chat_title == "Amazon"


# ------------------------------------------------------------------ gui/widgets.py & gui/chart.py
def test_widgets_and_price_chart(tk_root):
    from gui.chart import PriceChart
    from gui.widgets import BadgePill, KpiCard, OfferCard, SparklineCanvas

    spark = SparklineCanvas(tk_root, prices=[300.0, 280.0, 250.0])
    spark.pack()
    assert spark.canvas.find_all()
    spark.set_prices([250.0, 310.0])
    assert spark.canvas.find_all()

    pill = BadgePill(tk_root, "-20%", kind="success")
    pill.pack()
    assert pill.label.cget("text") == "-20%"
    pill.set_text("Alvo", kind="warning")
    assert pill.label.cget("text") == "Alvo"

    kpi = KpiCard(tk_root, "Em Oferta", value="3", subtitle="abaixo da média", tone="success")
    kpi.pack()
    kpi.update_kpi("5", "atualizado", tone="accent")
    assert kpi.value_label.cget("text") == "5"
    assert kpi.subtitle_label.cget("text") == "atualizado"

    now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    offer = _Offer(now, 249.90, title="Air Fryer 4L", chat_title="Promobit")
    clicked = []
    card = OfferCard(
        tk_root,
        offer,
        avg_price=350.0,
        min_price=249.90,
        target_price=260.0,
        sparkline_prices=[350.0, 300.0, 249.90],
        on_history=lambda o: clicked.append(("history", o.price)),
        on_alert=lambda o: clicked.append(("alert", o.price)),
        on_open=lambda o: clicked.append(("open", o.price)),
    )
    card.pack()
    assert len(card.badge_pills) == 3
    card.set_selected(True)
    card.history_btn.invoke()
    card.alert_btn.invoke()
    card.open_btn.invoke()
    assert clicked == [("history", 249.90), ("alert", 249.90), ("open", 249.90)]

    chart = PriceChart(tk_root)
    chart.pack()
    chart.plot([_Offer(now - timedelta(days=1), 320.0), offer], target_price=260.0)
    assert chart._target_price == 260.0
    assert chart._last is not None and not chart._last.empty


# ------------------------------------------------------------------ gui/dialogs.py
def test_radar_dialogs_instantiate_and_submit(tk_root):
    from gui.dialogs import HistoryDetailDialog, NewAlertDialog, RecordPriceDialog

    now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    offers = [_Offer(now - timedelta(hours=2), 310.0), _Offer(now, 279.0)]

    hist_dlg = HistoryDetailDialog(
        tk_root,
        query="Air Fryer",
        points=offers,
        cheapest=offers,
        target_price=280.0,
    )
    tk_root.update_idletasks()
    assert hist_dlg.query == "Air Fryer"
    hist_dlg._close()

    alert_submitted = []
    alert_dlg = NewAlertDialog(
        tk_root,
        initial_query="Air Fryer",
        initial_price="280,00",
        on_submit=lambda q, p: alert_submitted.append((q, p)),
    )
    tk_root.update_idletasks()
    alert_dlg._submit()
    assert alert_submitted == [("Air Fryer", 280.0)]

    price_submitted = []
    price_dlg = RecordPriceDialog(
        tk_root,
        initial_title="Air Fryer",
        initial_store="Amazon",
        initial_link="https://amazon.com.br/x",
        on_submit=lambda t, p, s, l: price_submitted.append((t, p, s, l)),
    )
    price_dlg.price_entry.insert(0, "269,90")
    tk_root.update_idletasks()
    price_dlg._submit()
    assert price_submitted == [("Air Fryer", "269,90", "Amazon", "https://amazon.com.br/x")]


# ------------------------------------------------------------------ service._ensure_valid_telethon_session
def test_ensure_valid_telethon_session(tmp_path):
    import sqlite3
    from service import _ensure_valid_telethon_session

    broken_base = tmp_path / "broken"
    broken_file = tmp_path / "broken.session"
    broken_wal = tmp_path / "broken.session-wal"
    conn = sqlite3.connect(str(broken_file))
    conn.execute("CREATE TABLE version (version INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE sessions (dc_id INTEGER PRIMARY KEY, auth_key BLOB)")
    conn.commit()
    conn.close()
    broken_wal.write_bytes(b"wal")

    _ensure_valid_telethon_session(broken_base)
    assert not broken_file.exists()
    assert not broken_wal.exists()

    valid_file = tmp_path / "valid.session"
    conn = sqlite3.connect(str(valid_file))
    conn.execute("CREATE TABLE version (version INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO version (version) VALUES (7)")
    conn.commit()
    conn.close()

    _ensure_valid_telethon_session(valid_file)
    assert valid_file.exists()

