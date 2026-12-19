"""Componentes reutilizáveis do Radar de Preços (CustomTkinter)."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Sequence

import customtkinter as ctk

from gui import theme
from gui.helpers import OfferLike, classify_offer_badges, fmt_datetime, fmt_money

_BADGE_STYLES: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    "success": (theme.BADGE_SUCCESS_BG, theme.BADGE_SUCCESS_FG),
    "warning": (theme.BADGE_WARNING_BG, theme.BADGE_WARNING_FG),
    "danger": (theme.BADGE_DANGER_BG, theme.BADGE_DANGER_FG),
    "info": (theme.BADGE_INFO_BG, theme.BADGE_INFO_FG),
    "neutral": (theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG),
}

_KPI_TONES: dict[str, str | tuple[str, str]] = {
    "neutral": theme.TEXT_PRIMARY,
    "accent": theme.ACCENT,
    "success": theme.PRICE_GOOD,
    "warning": theme.WARNING,
    "danger": theme.DANGER,
}


class SparklineCanvas(ctk.CTkFrame):
    """Mini gráfico de tendência (sparkline) sobre ``tk.Canvas``."""

    def __init__(
        self,
        master,
        prices: Sequence[float] = (),
        width: int = 96,
        height: int = 40,
        falling_good: bool = True,
        **kwargs,
    ):
        bg_override = kwargs.pop("bg", None)
        fg_color = kwargs.pop("fg_color", "transparent")
        super().__init__(master, width=width, height=height, fg_color=fg_color, **kwargs)
        self.pack_propagate(False)
        self._width = int(width)
        self._height = int(height)
        self._falling_good = falling_good
        self._bg_override = bg_override
        self._prices: list[float] = []

        self.canvas = tk.Canvas(
            self,
            width=self._width,
            height=self._height,
            highlightthickness=0,
            borderwidth=0,
            bg=self._resolve_bg(),
        )
        self.canvas.pack(fill="both", expand=True)
        self.set_prices(prices)

    def _resolve_bg(self) -> str:
        if self._bg_override:
            return theme.mode_color(self._bg_override)
        return theme.mode_color(theme.CARD_BG)

    def set_prices(self, prices: Sequence[float]) -> None:
        self._prices = [float(p) for p in prices if p is not None]
        self._draw_sparkline()

    def refresh_theme(self) -> None:
        self._draw_sparkline()

    def _trend_color(self) -> str:
        if len(self._prices) < 2:
            return theme.mode_color(theme.MUTED_TEXT)
        rising = self._prices[-1] > self._prices[0]
        is_good = (not rising) if self._falling_good else (self._prices[-1] >= self._prices[0])
        return theme.mode_color(theme.PRICE_GOOD if is_good else theme.DANGER)

    def _draw_sparkline(self) -> None:
        self.canvas.delete("all")
        self.canvas.configure(bg=self._resolve_bg())
        if not self._prices:
            return

        w, h = self._width, self._height
        pad_x, pad_y = 4, 5
        color = self._trend_color()

        if len(self._prices) == 1:
            cx, cy = w / 2.0, h / 2.0
            self.canvas.create_oval(cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5,
                                    fill=color, outline="")
            return

        lo = min(self._prices)
        hi = max(self._prices)
        span_x = max(w - 2 * pad_x, 1)
        span_y = max(h - 2 * pad_y, 1)
        n = len(self._prices)

        coords: list[float] = []
        for idx, val in enumerate(self._prices):
            x = pad_x + (idx / (n - 1)) * span_x
            if hi == lo:
                y = h / 2.0
            else:
                y = pad_y + (1.0 - (val - lo) / (hi - lo)) * span_y
            coords.extend((x, y))

        self.canvas.create_line(
            *coords,
            fill=color,
            width=1.8,
            capstyle=tk.ROUND,
            joinstyle=tk.ROUND,
        )
        lx, ly = coords[-2], coords[-1]
        self.canvas.create_oval(lx - 2.2, ly - 2.2, lx + 2.2, ly + 2.2,
                                fill=color, outline="")


class BadgePill(ctk.CTkFrame):
    """Selo compacto colorido para descontos e status."""

    def __init__(self, master, text: str, kind: str = "neutral", **kwargs):
        corner_radius = kwargs.pop("corner_radius", 999)
        self._kind = kind if kind in _BADGE_STYLES else "neutral"
        bg, fg = _BADGE_STYLES[self._kind]
        super().__init__(master, fg_color=bg, corner_radius=corner_radius, **kwargs)
        self.label = ctk.CTkLabel(
            self,
            text=text,
            text_color=fg,
            font=theme.font_caption(11, "bold"),
            height=18,
        )
        self.label.pack(padx=8, pady=2)

    def set_text(self, text: str, kind: str | None = None) -> None:
        if kind is not None:
            self._kind = kind if kind in _BADGE_STYLES else "neutral"
            bg, fg = _BADGE_STYLES[self._kind]
            self.configure(fg_color=bg)
            self.label.configure(text_color=fg)
        self.label.configure(text=text)


class KpiCard(ctk.CTkFrame):
    """Cartão de métrica (KPI) do cabeçalho do Radar de Preços."""

    def __init__(
        self,
        master,
        label: str,
        value: str = "—",
        subtitle: str = "",
        tone: str = "neutral",
        **kwargs,
    ):
        kwargs.setdefault("fg_color", theme.CARD_BG)
        kwargs.setdefault("corner_radius", theme.RADIUS_CARD)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", theme.CARD_BORDER)
        super().__init__(master, **kwargs)

        self._tone = tone if tone in _KPI_TONES else "neutral"
        self.title_label = ctk.CTkLabel(
            self,
            text=label,
            font=theme.font_caption(11, "bold"),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        )
        self.title_label.pack(fill="x", padx=14, pady=(10, 2))

        self.value_label = ctk.CTkLabel(
            self,
            text=value,
            font=theme.font_kpi(24, "bold"),
            text_color=_KPI_TONES[self._tone],
            anchor="w",
        )
        self.value_label.pack(fill="x", padx=14, pady=(0, 2))

        self.subtitle_label = ctk.CTkLabel(
            self,
            text=subtitle,
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        )
        self.subtitle_label.pack(fill="x", padx=14, pady=(0, 10))

    def update_kpi(self, value: str, subtitle: str = "", tone: str | None = None) -> None:
        if tone is not None:
            self._tone = tone if tone in _KPI_TONES else "neutral"
            self.value_label.configure(text_color=_KPI_TONES[self._tone])
        self.value_label.configure(text=value)
        self.subtitle_label.configure(text=subtitle)


class OfferCard(ctk.CTkFrame):
    """Cartão de oferta com preço, selos, sparkline e ações rápidas."""

    def __init__(
        self,
        master,
        offer: OfferLike,
        *,
        avg_price: float | None = None,
        min_price: float | None = None,
        target_price: float | None = None,
        sparkline_prices: Sequence[float] = (),
        selected: bool = False,
        on_select: Callable[[OfferLike], None] | None = None,
        on_history: Callable[[OfferLike], None] | None = None,
        on_alert: Callable[[OfferLike], None] | None = None,
        on_open: Callable[[OfferLike], None] | None = None,
        **kwargs,
    ):
        kwargs.setdefault("fg_color", theme.CARD_BG)
        kwargs.setdefault("corner_radius", theme.RADIUS_CARD)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", theme.ACCENT if selected else theme.CARD_BORDER)
        super().__init__(master, **kwargs)

        self.offer = offer
        self._selected = selected
        self._on_select = on_select

        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_columnconfigure(2, weight=0)

        # Coluna principal: título, loja/timestamp e selos
        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=0, column=0, sticky="nsew", padx=(14, 10), pady=10)

        title_text = " ".join((getattr(offer, "title", "") or "").split()) or "Oferta sem título"
        self.title_label = ctk.CTkLabel(
            info,
            text=title_text,
            font=theme.font_title(14, "bold"),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=460,
        )
        self.title_label.pack(fill="x", anchor="w")

        chat = getattr(offer, "chat_title", "") or "Grupo"
        posted_at = getattr(offer, "posted_at", None)
        meta_text = f"{chat} · {fmt_datetime(posted_at)}"
        self.meta_label = ctk.CTkLabel(
            info,
            text=meta_text,
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        )
        self.meta_label.pack(fill="x", anchor="w", pady=(2, 6))

        price = float(getattr(offer, "price", 0.0) or 0.0)
        badges = classify_offer_badges(
            price,
            avg_price=avg_price,
            min_price=min_price,
            target_price=target_price,
        )
        self.badges_frame = ctk.CTkFrame(info, fg_color="transparent")
        self.badges_frame.pack(fill="x", anchor="w")
        self.badge_pills: list[BadgePill] = []
        for b in badges:
            pill = BadgePill(self.badges_frame, b.text, kind=b.kind)
            pill.pack(side="left", padx=(0, 6))
            self.badge_pills.append(pill)

        # Coluna central: preço + referência + sparkline
        price_col = ctk.CTkFrame(self, fg_color="transparent")
        price_col.grid(row=0, column=1, sticky="ns", padx=8, pady=10)

        has_good_badge = any(b.kind in ("success", "info") for b in badges)
        price_color = theme.PRICE_GOOD if has_good_badge else theme.TEXT_PRIMARY
        self.price_label = ctk.CTkLabel(
            price_col,
            text=fmt_money(price),
            font=theme.font_kpi(19, "bold"),
            text_color=price_color,
            anchor="e",
        )
        self.price_label.pack(anchor="e")

        if avg_price is not None:
            ref_text = f"média {fmt_money(avg_price)}"
        elif target_price is not None:
            ref_text = f"alvo {fmt_money(target_price)}"
        else:
            ref_text = ""
        self.ref_label = ctk.CTkLabel(
            price_col,
            text=ref_text,
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
            anchor="e",
        )
        self.ref_label.pack(anchor="e", pady=(0, 4))

        self.sparkline = SparklineCanvas(
            price_col,
            prices=sparkline_prices,
            width=96,
            height=40,
        )
        self.sparkline.pack(anchor="e")

        # Coluna direita: ações
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=2, sticky="ns", padx=(8, 14), pady=10)

        self.history_btn = ctk.CTkButton(
            actions,
            text="Histórico",
            width=86,
            height=26,
            corner_radius=theme.RADIUS_CONTROL,
            font=theme.font_caption(11, "bold"),
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            text_color=theme.TEXT_PRIMARY,
            state="normal" if on_history else "disabled",
            command=(lambda: on_history(self.offer)) if on_history else None,
        )
        self.history_btn.pack(pady=(0, 4))

        self.alert_btn = ctk.CTkButton(
            actions,
            text="Alerta",
            width=86,
            height=26,
            corner_radius=theme.RADIUS_CONTROL,
            font=theme.font_caption(11, "bold"),
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            text_color=theme.ACCENT,
            state="normal" if on_alert else "disabled",
            command=(lambda: on_alert(self.offer)) if on_alert else None,
        )
        self.alert_btn.pack(pady=(0, 4))

        has_link = bool(getattr(offer, "link", None))
        self.open_btn = ctk.CTkButton(
            actions,
            text="Abrir",
            width=86,
            height=26,
            corner_radius=theme.RADIUS_CONTROL,
            font=theme.font_caption(11, "bold"),
            fg_color=theme.ACCENT if has_link and on_open else theme.SURFACE_ALT,
            hover_color=theme.PRIMARY_HOVER if has_link and on_open else theme.CARD_HOVER,
            text_color=theme.PRIMARY_FG if has_link and on_open else theme.MUTED_TEXT,
            state="normal" if (has_link and on_open) else "disabled",
            command=(lambda: on_open(self.offer)) if (has_link and on_open) else None,
        )
        self.open_btn.pack()

        if on_select is not None:
            for widget in (self, info, self.title_label, self.meta_label, price_col, self.price_label, self.ref_label):
                widget.bind("<Button-1>", self._handle_select, add="+")

    def _handle_select(self, _event=None) -> None:
        if self._on_select is not None:
            self._on_select(self.offer)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.configure(border_color=theme.ACCENT if selected else theme.CARD_BORDER)
