"""Lógica pura do "hover" do gráfico de preços (sem Tk/matplotlib, testável).

- agrupa as ofertas por dia local (America/Sao_Paulo);
- acha o dia mais próximo do cursor e a oferta (ponto) sob o cursor;
- formata os textos do tooltip;
- decide onde colocar o tooltip para ele não sair da área do gráfico.
"""
from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np

from monitor.gui.helpers import TZ, fmt_count, fmt_money, to_local

WEEKDAYS_PT = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
TITLE_MAX = 45
POINT_RADIUS_PX = 6.0


@dataclass
class DaySummary:
    day: date
    x: datetime                 # meio-dia local (mesmo x da linha "Menor preço do dia")
    min_price: float
    max_price: float
    count: int
    cheapest: object            # oferta mais barata do dia (a mais recente em caso de empate)
    offers: list = field(default_factory=list)


# ------------------------------------------------------------------ agrupamento
def group_offers_by_day(offers, tz: ZoneInfo = TZ) -> list[DaySummary]:
    """Resumo por dia local, em ordem cronológica."""
    buckets: dict[date, list] = {}
    for o in offers:
        buckets.setdefault(to_local(o.posted_at).astimezone(tz).date(), []).append(o)
    out: list[DaySummary] = []
    for d in sorted(buckets):
        items = sorted(buckets[d], key=lambda o: to_local(o.posted_at))
        prices = [float(o.price) for o in items]
        cheapest = min(items, key=lambda o: (float(o.price), -to_local(o.posted_at).timestamp()))
        out.append(DaySummary(
            day=d,
            x=datetime(d.year, d.month, d.day, 12, tzinfo=tz),
            min_price=min(prices),
            max_price=max(prices),
            count=len(items),
            cheapest=cheapest,
            offers=items,
        ))
    return out


def nearest_index(sorted_xs: Sequence[float], x: float) -> int | None:
    """Índice do valor de `sorted_xs` (crescente) mais próximo de `x`; None se vazio."""
    if not sorted_xs or x is None or math.isnan(x):
        return None
    i = bisect.bisect_left(sorted_xs, x)
    if i <= 0:
        return 0
    if i >= len(sorted_xs):
        return len(sorted_xs) - 1
    return i if (sorted_xs[i] - x) < (x - sorted_xs[i - 1]) else i - 1


def nearest_point(points_px: Sequence[tuple[float, float]], px: float, py: float,
                  radius: float = POINT_RADIUS_PX) -> int | None:
    """Índice do ponto (em pixels) mais próximo de (px, py) dentro de `radius`; senão None.

    Vetorizado com numpy: ~1000 pontos por movimento do mouse custam microssegundos."""
    pts = np.asarray(points_px, dtype=float).reshape(-1, 2)
    if not len(pts):
        return None
    d2 = (pts[:, 0] - px) ** 2 + (pts[:, 1] - py) ** 2
    i = int(np.argmin(d2))
    return i if d2[i] <= radius * radius else None


# ------------------------------------------------------------------ textos
def truncate(text: str, limit: int = TITLE_MAX) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: max(limit - 1, 1)].rstrip() + "…"


def fmt_day(d: date) -> str:
    """'sáb, 14/11/2026'."""
    return f"{WEEKDAYS_PT[d.weekday()]}, {d.strftime('%d/%m/%Y')}"


def day_tooltip_text(s: DaySummary) -> str:
    c = s.cheapest
    lines = [
        f"{fmt_day(s.day)} · {fmt_count(s.count)}",
        f"Menor: {fmt_money(s.min_price)}",
        f"Maior: {fmt_money(s.max_price)}",
        f"Mais barata: {truncate(getattr(c, 'title', '') or 'sem título')}",
        f"Grupo: {truncate(getattr(c, 'chat_title', '') or '—', 30)}",
    ]
    return "\n".join(lines)


def offer_tooltip_text(offer) -> str:
    local = to_local(offer.posted_at)
    lines = [
        fmt_money(float(offer.price)),
        f"{fmt_day(local.date())} {local.strftime('%H:%M')}",
        truncate(getattr(offer, "title", "") or "sem título"),
        f"Grupo: {truncate(getattr(offer, 'chat_title', '') or '—', 30)}",
    ]
    if getattr(offer, "link", None):
        lines.append("Clique para abrir o link")
    return "\n".join(lines)


# ------------------------------------------------------------------ posicionamento
def place_tooltip(px: float, py: float, box_w: float, box_h: float,
                  bounds: tuple[float, float, float, float],
                  offset: float = 14.0) -> tuple[float, float, bool, bool]:
    """Canto inferior esquerdo (x, y) do tooltip em pixels (origem embaixo, y para cima).

    Padrão: à direita e abaixo do cursor. Vira para a esquerda se não couber à direita e
    para cima se não couber abaixo; por fim, prende dentro de `bounds` (x0, y0, x1, y1).
    Retorna (x, y, virou_esquerda, virou_cima)."""
    x0, y0, x1, y1 = bounds
    left = px + offset
    flip_x = left + box_w > x1 and (px - offset - box_w >= x0 or px - x0 > x1 - px)
    if flip_x:
        left = px - offset - box_w
    bottom = py - offset - box_h
    flip_y = bottom < y0 and (py + offset + box_h <= y1 or y1 - py > py - y0)
    if flip_y:
        bottom = py + offset
    left = min(max(left, x0), max(x1 - box_w, x0))
    bottom = min(max(bottom, y0), max(y1 - box_h, y0))
    return left, bottom, flip_x, flip_y
