"""Histórico de preços de um produto (resposta para /preco e texto livre)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import db
from text_utils import fmt_brl, md_safe, terms  # noqa: F401 (md_safe reexportado)

TZ = ZoneInfo("America/Sao_Paulo")
WINDOWS: list[tuple[str, timedelta]] = [
    ("Últimas 24h", timedelta(hours=24)),
    ("Últimos 7 dias", timedelta(days=7)),
    ("Últimos 30 dias", timedelta(days=30)),
]
TOP_N = 5
TITLE_MAX = 60


def fmt_dt(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).strftime("%d/%m %H:%M")


def truncate(text: str, size: int = TITLE_MAX) -> str:
    text = " ".join(text.split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


WINDOW_DAYS: list[float] = [1, 7, 30]
CHEAPEST_N = 10


@dataclass
class WindowSummary:
    label: str                 # "Últimas 24h" | "Últimos 7 dias" | "Últimos 30 dias"
    days: float                # 1, 7, 30
    count: int
    min_price: float | None
    avg_price: float | None
    max_price: float | None
    last_price: float | None
    min_offer: db.Offer | None   # oferta mais barata da janela
    last_offer: db.Offer | None  # oferta mais recente da janela


@dataclass
class HistoryData:
    query: str
    windows: list[WindowSummary]   # sempre 3, na ordem 24h, 7d, 30d
    offers: list[db.Offer]         # todas as ofertas dos últimos 30 dias, ordem crescente
    cheapest: list[db.Offer]       # até 10 mais baratas dos 30 dias (preço crescente)


def _summarize(label: str, days: float, offers: list[db.Offer]) -> WindowSummary:
    if not offers:
        return WindowSummary(label, days, 0, None, None, None, None, None, None)
    lowest = min(offers, key=lambda o: (o.price, o.posted_at))
    latest = max(offers, key=lambda o: o.posted_at)
    return WindowSummary(
        label=label, days=days, count=len(offers),
        min_price=lowest.price,
        avg_price=sum(o.price for o in offers) / len(offers),
        max_price=max(o.price for o in offers),
        last_price=latest.price,
        min_offer=lowest, last_offer=latest,
    )


def get_history_data(query: str, now: datetime | None = None) -> HistoryData:
    """Dados estruturados do histórico de preços (24h, 7 e 30 dias)."""
    query = (query or "").strip()
    words = terms(query)
    now = now or datetime.now(timezone.utc)
    offers: list[db.Offer] = []
    if words:
        offers = db.search_offers(words, now - WINDOWS[-1][1])
    offers.sort(key=lambda o: o.posted_at)
    windows = [
        _summarize(label, days, [o for o in offers if o.posted_at >= now - delta])
        for (label, delta), days in zip(WINDOWS, WINDOW_DAYS)
    ]
    cheapest = sorted(offers, key=lambda o: (o.price, -o.posted_at.timestamp()))[:CHEAPEST_N]
    return HistoryData(query=query, windows=windows, offers=offers, cheapest=cheapest)


def _where(o: db.Offer) -> str:
    return f"{md_safe(o.chat_title)}, {fmt_dt(o.posted_at)}"


def _format_window(w: WindowSummary) -> list[str]:
    if not w.count:
        return [f"**{w.label}:** nenhuma oferta"]
    s = "oferta" if w.count == 1 else "ofertas"
    return [
        f"**{w.label}:** {w.count} {s}",
        f"  • Menor: {fmt_brl(w.min_price)} ({_where(w.min_offer)})",
        f"  • Média: {fmt_brl(w.avg_price)}",
        f"  • Maior: {fmt_brl(w.max_price)}",
        f"  • Último visto: {fmt_brl(w.last_price)} ({_where(w.last_offer)})",
    ]


def _format_top(cheapest: list[db.Offer]) -> list[str]:
    cheapest = cheapest[:TOP_N]
    lines = [f"**Top {len(cheapest)} mais baratas (30 dias):**"]
    for i, o in enumerate(cheapest, 1):
        lines.append(f"{i}. {md_safe(truncate(o.title))}")
        lines.append(f"   {fmt_brl(o.price)} · {_where(o)}")
        if o.link:
            lines.append(f"   {o.link}")
    return lines


def _not_found(query: str) -> str:
    return (
        f"Nenhuma oferta encontrada para \"{md_safe(query)}\" nos últimos 30 dias.\n\n"
        "Dica: use menos palavras ou termos mais genéricos (ex.: \"air fryer\" em vez do "
        "modelo completo). Todas as palavras precisam aparecer no título ou na descrição "
        "do produto na oferta."
    )


def price_history(query: str, now: datetime | None = None) -> str:
    """Resumo de preços de um produto nas janelas de 24h, 7 e 30 dias."""
    query = query.strip()
    if not terms(query):
        return "Informe o nome de um produto. Ex.: /preco air fryer"
    data = get_history_data(query, now)
    if not data.offers:
        return _not_found(query)
    lines = [f"📊 **Histórico de preços: {md_safe(query)}**", ""]
    for w in data.windows:
        lines += _format_window(w) + [""]
    lines += _format_top(data.cheapest)
    return "\n".join(lines)
