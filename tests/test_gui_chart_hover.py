"""Hover do gráfico: funções puras (gui/chart_hover.py) e o PriceChart com eventos sintéticos."""
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest

from monitor.gui import chart_hover as ch


@dataclass
class O:
    posted_at: datetime
    price: float
    title: str = "Air Fryer Mondial 4L"
    chat_title: str = "Promos"
    link: str | None = "https://example.com/p"


def utc(y, m, d, h=12, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=UTC)


# ------------------------------------------------------------------ agrupamento
def test_group_offers_by_local_day():
    offers = [
        O(utc(2026, 11, 10, 12), 300, title="A"),
        O(utc(2026, 11, 10, 20), 250, title="B"),
        # 02:00 UTC do dia 11 = 23:00 do dia 10 em São Paulo
        O(utc(2026, 11, 11, 2), 240, title="C", chat_title="Ofertas BR"),
        O(utc(2026, 11, 11, 15), 280, title="D"),
        O(utc(2026, 11, 12, 15), 260, title="E"),
    ]
    days = ch.group_offers_by_day(reversed(offers))
    assert [d.day for d in days] == [date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12)]
    d10 = days[0]
    assert (d10.min_price, d10.max_price, d10.count) == (240, 300, 3)
    assert d10.cheapest.title == "C"
    assert [o.title for o in d10.offers] == ["A", "B", "C"]  # cronológico
    assert d10.x.hour == 12 and d10.x.day == 10
    assert days[1].count == 1 and days[1].min_price == days[1].max_price == 280


def test_group_tie_prefers_most_recent_and_empty():
    offers = [O(utc(2026, 11, 10, 13), 100, title="old"), O(utc(2026, 11, 10, 18), 100, title="new")]
    assert ch.group_offers_by_day(offers)[0].cheapest.title == "new"
    assert ch.group_offers_by_day([]) == []


# ------------------------------------------------------------------ busca do mais próximo
@pytest.mark.parametrize("x,expected", [
    (-5, 0), (0, 0), (0.4, 0), (0.6, 1), (1.49, 1), (1.51, 2), (2, 2), (99, 2),
])
def test_nearest_index(x, expected):
    assert ch.nearest_index([0.0, 1.0, 2.0], x) == expected


def test_nearest_index_empty_and_nan():
    assert ch.nearest_index([], 1.0) is None
    assert ch.nearest_index([1.0], float("nan")) is None


def test_nearest_point_within_radius():
    pts = [(10, 10), (20, 10), (100, 50)]
    assert ch.nearest_point(pts, 12, 11, radius=6) == 0
    assert ch.nearest_point(pts, 17, 10, radius=6) == 1
    assert ch.nearest_point(pts, 60, 30, radius=6) is None
    assert ch.nearest_point([], 1, 1) is None


# ------------------------------------------------------------------ textos
def test_fmt_day_weekday_pt_br():
    assert ch.fmt_day(date(2026, 11, 14)) == "sáb, 14/11/2026"
    assert ch.fmt_day(date(2026, 11, 16)) == "seg, 16/11/2026"
    assert ch.fmt_day(date(2026, 11, 15)) == "dom, 15/11/2026"


def test_truncate():
    assert ch.truncate("  curto \n texto ") == "curto texto"
    long = "x" * 60
    out = ch.truncate(long, 45)
    assert len(out) == 45 and out.endswith("…")


def test_day_tooltip_text():
    offers = [O(utc(2026, 11, 14, 15), 349.9, title="Air Fryer Philco"),
              O(utc(2026, 11, 14, 18), 299.9, title="Air Fryer Mondial " + "Preta " * 10,
                chat_title="Promobit")]
    [day] = ch.group_offers_by_day(offers)
    lines = ch.day_tooltip_text(day).splitlines()
    assert lines[0] == "sáb, 14/11/2026 · 2 ofertas"
    assert lines[1] == "Menor: R$ 299,90"
    assert lines[2] == "Maior: R$ 349,90"
    assert lines[3].startswith("Mais barata: Air Fryer Mondial") and lines[3].endswith("…")
    assert len(lines[3]) == len("Mais barata: ") + 45
    assert lines[4] == "Grupo: Promobit"


def test_offer_tooltip_text_uses_sao_paulo_time():
    # 02:30 UTC de 15/11 = 23:30 de 14/11 (sábado) em São Paulo
    text = ch.offer_tooltip_text(O(utc(2026, 11, 15, 2, 30), 1234.5, title="TV 50"))
    assert text.splitlines() == ["R$ 1.234,50", "sáb, 14/11/2026 23:30", "TV 50",
                                 "Grupo: Promos", "Clique para abrir o link"]
    no_link = ch.offer_tooltip_text(O(utc(2026, 11, 15), 10, link=None))
    assert "Clique" not in no_link


# ------------------------------------------------------------------ posicionamento
BOUNDS = (0, 0, 400, 200)


def test_place_tooltip_default_right_below():
    x, y, fx, fy = ch.place_tooltip(100, 150, 80, 40, BOUNDS, offset=10)
    assert (x, y, fx, fy) == (110, 100, False, False)


def test_place_tooltip_flips_left_near_right_edge():
    x, y, fx, fy = ch.place_tooltip(380, 150, 80, 40, BOUNDS, offset=10)
    assert fx and x == 290 and not fy


def test_place_tooltip_flips_up_near_bottom():
    x, y, fx, fy = ch.place_tooltip(100, 20, 80, 40, BOUNDS, offset=10)
    assert fy and y == 30 and not fx


def test_place_tooltip_clamped_inside_bounds():
    # caixa maior que o espaço dos dois lados: fica presa dentro da área
    for px, py in [(5, 5), (395, 195), (200, 100), (0, 200)]:
        x, y, _fx, _fy = ch.place_tooltip(px, py, 150, 90, BOUNDS, offset=10)
        assert 0 <= x and x + 150 <= 400
        assert 0 <= y and y + 90 <= 200


# ------------------------------------------------------------------ PriceChart (Tk)
def _tk_available() -> bool:
    try:
        import tkinter
        r = tkinter.Tk()
        r.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def chart():
    if not _tk_available():
        pytest.skip("Tk indisponível")
    ctk = pytest.importorskip("customtkinter")
    from monitor.gui.chart import PriceChart
    root = ctk.CTk()
    root.geometry("900x360")
    c = PriceChart(root)
    c.pack(fill="both", expand=True)
    root.update()
    yield c
    root.destroy()


def _move(c, x, y, name="motion_notify_event", button=None):
    from matplotlib.backend_bases import MouseEvent
    ev = MouseEvent(name, c.canvas, x, y, button=button)
    c.canvas.callbacks.process(name, ev)
    return ev


def test_chart_hover_day_offer_click_and_leave(chart, monkeypatch):
    import matplotlib.dates as mdates
    now = utc(2026, 11, 14, 15)
    offers = [O(now - timedelta(days=d, hours=h), 300 + 10 * d + h, title=f"Item {d}-{h}",
                link=f"https://x.y/{d}{h}") for d in range(10) for h in range(3)]
    chart.plot(offers)
    chart.canvas.draw()
    chart.update()
    ax = chart.ax
    # cursor perto (mas fora de qualquer ponto) do dia mais recente, no alto do gráfico
    day = chart._days[-1]
    px, _ = ax.transData.transform((mdates.date2num(day.x), day.min_price))
    top = ax.bbox.y1 - 5
    _move(chart, px + 3, top)
    assert chart.hover_text.startswith("sáb, 14/11/2026 · 3 ofertas")
    assert "Menor: R$ 300,00" in chart.hover_text
    assert chart._guide.get_visible() and chart._marker.get_visible()
    # o tooltip ficou dentro da área do gráfico (virou para baixo/esquerda se preciso)
    ext = chart._tip.get_bbox_patch().get_window_extent(chart.canvas.get_renderer())
    assert ext.x0 >= ax.bbox.x0 - 1 and ext.x1 <= ax.bbox.x1 + 1
    assert ext.y0 >= ax.bbox.y0 - 1 and ext.y1 <= ax.bbox.y1 + 1

    # sobre um ponto exato: mostra a oferta; clique abre o link
    i = 5
    ox, oy = chart._points_px()[i]
    _move(chart, ox + 1, oy - 1)
    offer = chart._offers[i]
    assert chart.hover_text.splitlines()[2] == offer.title
    opened = []
    monkeypatch.setattr("monitor.gui.chart.webbrowser.open", opened.append)
    _move(chart, ox + 1, oy - 1, name="button_press_event", button=1)
    assert opened == [offer.link]

    # saiu do gráfico: tudo some
    chart.canvas.callbacks.process("figure_leave_event", None)
    assert chart.hover_text == "" and not chart._guide.get_visible()

    # replot/clear remove o hover e não quebra com motion
    chart.clear("vazio")
    chart.canvas.draw()
    _move(chart, px, top)
    assert chart.hover_text == ""
