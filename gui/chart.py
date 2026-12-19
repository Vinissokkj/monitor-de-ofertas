"""Gráfico de preço x tempo (30 dias) com matplotlib embutido no Tk.

Passar o mouse sobre o gráfico mostra uma linha-guia no dia mais próximo e um tooltip com
o resumo do dia; sobre um ponto (oferta) mostra a oferta e o clique abre o link.
O hover é desenhado com "blitting" (só os artistas animados são redesenhados).
"""
from __future__ import annotations

import webbrowser
from datetime import timedelta

import customtkinter as ctk
import matplotlib

matplotlib.use("TkAgg")
import matplotlib.dates as mdates  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # noqa: E402
from matplotlib.dates import AutoDateLocator, DateFormatter  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
from matplotlib.transforms import IdentityTransform  # noqa: E402

from gui import theme  # noqa: E402
from gui.chart_hover import (  # noqa: E402
    POINT_RADIUS_PX,
    day_tooltip_text,
    group_offers_by_day,
    nearest_index,
    nearest_point,
    offer_tooltip_text,
    place_tooltip,
)
from gui.helpers import TZ, ChartData, build_chart_data, fmt_money  # noqa: E402

TIP_FONT_SIZE = 8.5
TIP_PAD = 0.6          # padding do quadro do tooltip (fração do tamanho da fonte)


def _axis_money(value: float, _pos=None) -> str:
    if value >= 1000:
        return "R$ " + f"{value:,.0f}".replace(",", ".")
    return "R$ " + f"{value:,.0f}"


class PriceChart(ctk.CTkFrame):
    def __init__(self, master, **kwargs):
        super().__init__(master, fg_color=theme.CARD_BG, corner_radius=theme.RADIUS_CARD,
                         border_width=1, border_color=theme.CARD_BORDER, **kwargs)
        self.figure = Figure(figsize=(8, 2.6), dpi=96)
        self.ax = self.figure.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self)
        widget = self.canvas.get_tk_widget()
        widget.configure(highlightthickness=0, borderwidth=0)
        widget.pack(fill="both", expand=True, padx=6, pady=6)
        self._last: ChartData | None = None
        self._target_price: float | None = None
        self._message = "Pesquise um produto para ver o histórico de preços."

        # estado do hover
        self._offers: list = []           # ofertas em ordem cronológica (= pontos do scatter)
        self._days = []                   # list[DaySummary]
        self._day_nums: list[float] = []  # x (date2num) de cada dia
        self._pt_data = np.empty((0, 2))  # (x, preço) de cada oferta
        self._pt_px: np.ndarray | None = None   # cache em pixels (invalidado a cada draw)
        self._bg = None                   # fundo para blitting
        self._guide = self._marker = self._tip = None
        self._hover_offer = None          # oferta sob o cursor (clique abre o link)
        self._hover_key = None
        self._cursor = ""

        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("axes_leave_event", lambda _e: self.hide_hover())
        self.canvas.mpl_connect("figure_leave_event", lambda _e: self.hide_hover())
        self.canvas.mpl_connect("button_press_event", self._on_click)
        self._redraw()

    def plot(self, offers, *, target_price: float | None = None) -> None:
        """Plota o histórico de ofertas com linha opcional de preço-alvo."""
        offers = sorted(offers, key=lambda o: o.posted_at)
        self._last = build_chart_data(offers)
        self._offers = offers
        self._days = group_offers_by_day(offers)
        self._target_price = float(target_price) if target_price is not None else None
        self._message = "Nenhuma oferta nos últimos 30 dias."
        self._redraw()

    def show_offers(self, offers, *, target_price: float | None = None) -> None:
        self.plot(offers, target_price=target_price)

    def clear(self, message: str) -> None:
        self._last = None
        self._offers = []
        self._days = []
        self._target_price = None
        self._message = message
        self._redraw()

    def refresh_theme(self) -> None:
        self._redraw()

    # ---------------------------------------------------------------- desenho
    def _colors(self) -> dict:
        return theme.CHART_COLORS["dark" if theme.is_dark() else "light"]

    def _redraw(self) -> None:
        c = self._colors()
        try:
            widget = self.canvas.get_tk_widget()
            widget.configure(bg=c["bg"])
        except Exception:  # noqa: BLE001
            pass
        self._bg = None
        self._pt_px = None
        self._hover_offer = None
        self._hover_key = None
        self._guide = self._marker = self._tip = None
        self._set_cursor("")
        fig, ax = self.figure, self.ax
        ax.clear()
        fig.patch.set_facecolor(c["bg"])
        ax.set_facecolor(c["bg"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(c["grid"])
        ax.tick_params(colors=c["fg"], labelsize=9, length=0)

        data = self._last
        if data is None or data.empty:
            self._day_nums = []
            self._pt_data = np.empty((0, 2))
            ax.set_xticks([])
            ax.set_yticks([])
            ax.spines["left"].set_visible(False)
            ax.spines["bottom"].set_visible(False)
            ax.text(0.5, 0.5, self._message, ha="center", va="center",
                    transform=ax.transAxes, color=c["fg"], fontsize=11)
            fig.subplots_adjust(left=0.02, right=0.98, top=0.95, bottom=0.05)
            self.canvas.draw_idle()
            return

        bounds = list(data.prices)
        if self._target_price is not None:
            bounds.append(self._target_price)
        lo, hi = min(bounds), max(bounds)
        pad = (hi - lo) * 0.25 or max(hi * 0.08, 1)
        ylim_lo = max(lo - pad * 1.6, 0)
        ylim_hi = hi + pad

        ax.grid(True, axis="y", color=c["grid"], linewidth=0.6, alpha=0.65)
        ax.grid(False, axis="x")
        ax.set_axisbelow(True)
        ax.scatter(data.times, data.prices, s=18, color=c["points"], alpha=0.8,
                   label="Ofertas", zorder=2, linewidths=0)
        if data.daily:
            xs, ys = zip(*data.daily)
            ax.plot(xs, ys, color=c["line"], linewidth=2.2, marker="o", markersize=4,
                    label="Menor preço do dia", zorder=3)
            ax.fill_between(xs, ys, ylim_lo, color=c["fill"], alpha=0.35, zorder=1)
        if data.average is not None:
            ax.axhline(data.average, color=c["avg"], linewidth=1, linestyle=":", zorder=1)
            ax.annotate(f"média {fmt_money(data.average)}", xy=(1, data.average),
                        xycoords=("axes fraction", "data"), xytext=(-4, 4),
                        textcoords="offset points", ha="right", va="bottom",
                        color=c["fg"], fontsize=8)
        if self._target_price is not None:
            ax.axhline(self._target_price, color=c["target"], linewidth=1.3,
                       linestyle="--", label=f"Alvo {fmt_money(self._target_price)}", zorder=2)
        if data.lowest is not None:
            lx, ly = data.lowest
            t0, t1 = data.times[0], data.times[-1]
            near_end = t1 > t0 and (lx - t0) / (t1 - t0) > 0.7
            ax.axhline(ly, color=c["min"], linewidth=1.1, linestyle="--",
                       label=f"Mínimo {fmt_money(ly)}", zorder=2)
            ax.scatter([lx], [ly], s=70, color=c["line"], zorder=4,
                       edgecolors=c["bg"], linewidths=2)
            ax.annotate(f"menor: {fmt_money(ly)}\n{lx.strftime('%d/%m %H:%M')}",
                        xy=(lx, ly), xytext=(-10 if near_end else 10, 28),
                        textcoords="offset points",
                        ha="right" if near_end else "left", va="bottom", fontsize=8, color=c["line"],
                        fontweight="bold", zorder=5,
                        bbox={"boxstyle": "round,pad=0.3", "fc": c["bg"], "ec": c["line"],
                              "lw": 1},
                        arrowprops={"arrowstyle": "-", "color": c["line"], "lw": 1})

        ax.set_ylim(ylim_lo, ylim_hi)
        if len(set(data.times)) == 1:
            t = data.times[0]
            ax.set_xlim(t - timedelta(days=1), t + timedelta(days=1))
        ax.yaxis.set_major_formatter(FuncFormatter(_axis_money))
        ax.xaxis.set_major_locator(AutoDateLocator(tz=TZ, maxticks=10))
        ax.xaxis.set_major_formatter(DateFormatter("%d/%m", tz=TZ))
        leg = ax.legend(loc="upper left", fontsize=8, frameon=False, ncol=4)
        for text in leg.get_texts():
            text.set_color(c["fg"])
        fig.subplots_adjust(left=0.085, right=0.985, top=0.93, bottom=0.12)

        self._build_hover_artists(c, data)
        self.canvas.draw_idle()

    # ---------------------------------------------------------------- hover
    def _build_hover_artists(self, c: dict, data: ChartData) -> None:
        ax = self.ax
        self._day_nums = [float(mdates.date2num(d.x)) for d in self._days]
        self._pt_data = np.column_stack([mdates.date2num(data.times),
                                         np.asarray(data.prices, dtype=float)])
        x0 = data.times[0]
        # Artistas "animated": ficam fora do draw normal e são desenhados só no blit.
        self._guide = ax.axvline(x0, color=c["guide"], linewidth=1, linestyle="-",
                                 alpha=0.8, zorder=6, animated=True, visible=False)
        (self._marker,) = ax.plot([x0], [data.prices[0]], linestyle="none", marker="o",
                                  markersize=10, markerfacecolor=c["line"],
                                  markeredgecolor=c["bg"], markeredgewidth=2.2,
                                  zorder=7, animated=True, visible=False)
        self._tip = ax.text(0, 0, "", transform=IdentityTransform(), ha="left", va="bottom",
                            fontsize=TIP_FONT_SIZE, color=c["tip_fg"], linespacing=1.45,
                            zorder=8, animated=True, visible=False, clip_on=False,
                            bbox={"boxstyle": f"round,pad={TIP_PAD}", "fc": c["tip_bg"],
                                  "ec": c["tip_border"], "lw": 1})

    def _on_draw(self, _event) -> None:
        """Depois de cada desenho completo: guarda o fundo e redesenha o hover por cima."""
        try:
            self._bg = self.canvas.copy_from_bbox(self.figure.bbox)
        except Exception:  # noqa: BLE001
            self._bg = None
        self._pt_px = None
        if self._tip is not None and self._tip.get_visible():
            self._draw_overlay()

    def _points_px(self) -> np.ndarray:
        if self._pt_px is None:
            self._pt_px = (self.ax.transData.transform(self._pt_data)
                           if len(self._pt_data) else np.empty((0, 2)))
        return self._pt_px

    def _on_motion(self, event) -> None:
        if self._tip is None or not self._days:
            return
        if event.inaxes is not self.ax or event.xdata is None:
            self.hide_hover()
            return
        idx = nearest_point(self._points_px(), event.x, event.y, POINT_RADIUS_PX)
        if idx is not None:
            offer = self._offers[idx]
            x_num, y_val = self._pt_data[idx]
            anchor_px = tuple(self._points_px()[idx])
            text = offer_tooltip_text(offer)
            key = ("offer", idx)
        else:
            di = nearest_index(self._day_nums, float(event.xdata))
            if di is None:
                self.hide_hover()
                return
            day = self._days[di]
            offer = None
            x_num, y_val = self._day_nums[di], day.min_price
            day_px = self.ax.transData.transform((x_num, y_val))
            anchor_px = (float(day_px[0]), float(event.y))
            text = day_tooltip_text(day)
            key = ("day", di)
        self._hover_offer = offer
        self._set_cursor("hand2" if offer is not None and getattr(offer, "link", None) else "")
        if key != self._hover_key:
            self._hover_key = key
            self._guide.set_xdata([x_num, x_num])
            self._marker.set_data([x_num], [y_val])
            self._tip.set_text(text)
        self._guide.set_visible(True)
        self._marker.set_visible(True)
        self._tip.set_visible(True)
        self._position_tip(*anchor_px)
        self._blit()

    def _position_tip(self, px: float, py: float) -> None:
        renderer = self.canvas.get_renderer()
        self._tip.set_position((0, 0))
        ext = self._tip.get_window_extent(renderer)
        pad_px = TIP_PAD * TIP_FONT_SIZE * self.figure.dpi / 72.0
        box_w, box_h = ext.width + 2 * pad_px, ext.height + 2 * pad_px
        bb = self.ax.bbox
        if box_h > bb.height - 4 or box_w > bb.width - 4:
            bb = self.figure.bbox  # gráfico muito baixo (janela pequena): usa a figura toda
        bounds = (bb.x0 + 2, bb.y0 + 2, bb.x1 - 2, bb.y1 - 2)
        left, bottom, _fx, _fy = place_tooltip(px, py, box_w, box_h, bounds)
        self._tip.set_position((left + pad_px, bottom + pad_px))

    def _draw_overlay(self) -> None:
        for artist in (self._guide, self._marker, self._tip):
            if artist is not None and artist.get_visible():
                self.ax.draw_artist(artist)

    def _blit(self) -> None:
        if self._bg is None:
            return  # ainda não desenhou; o draw_event desenha o hover
        self.canvas.restore_region(self._bg)
        self._draw_overlay()
        self.canvas.blit(self.figure.bbox)

    def hide_hover(self) -> None:
        self._hover_offer = None
        self._hover_key = None
        self._set_cursor("")
        if self._tip is None or not self._tip.get_visible():
            return
        for artist in (self._guide, self._marker, self._tip):
            artist.set_visible(False)
        self._blit()

    @property
    def hover_text(self) -> str:
        """Texto do tooltip visível ('' se oculto) — útil para testes."""
        if self._tip is None or not self._tip.get_visible():
            return ""
        return self._tip.get_text()

    def _on_click(self, event) -> None:
        if getattr(event, "button", None) != 1:
            return
        offer = self._hover_offer
        link = getattr(offer, "link", None) if offer is not None else None
        if link:
            webbrowser.open(link)

    def _set_cursor(self, cursor: str) -> None:
        if cursor == self._cursor:
            return
        self._cursor = cursor
        try:
            self.canvas.get_tk_widget().configure(cursor=cursor)
        except Exception:  # noqa: BLE001
            pass
