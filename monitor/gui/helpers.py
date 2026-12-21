"""Funções puras da interface (sem Tk): formatação, preparo de dados do gráfico etc."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from monitor.text_utils import fmt_brl

TZ = ZoneInfo("America/Sao_Paulo")
EMPTY = "—"
LOG_MAX_LINES = 500


class OfferLike(Protocol):
    posted_at: datetime
    price: float
    title: str
    chat_title: str
    link: str | None


# ------------------------------------------------------------------ formatação
def fmt_money(value: float | None) -> str:
    """'R$ 1.234,56' ou '—' quando não há valor."""
    return EMPTY if value is None else fmt_brl(value)


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(TZ)


def fmt_datetime(dt: datetime | None) -> str:
    """'dd/mm/aaaa HH:MM' no horário de Brasília, ou '—'."""
    return EMPTY if dt is None else to_local(dt).strftime("%d/%m/%Y %H:%M")


def fmt_count(n: int, singular: str = "oferta", plural: str = "ofertas") -> str:
    return f"{n} {singular if n == 1 else plural}"


def fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def parse_price_input(text: str, parser: Callable[[str], float | None]) -> float | None:
    """Aceita o que o usuário digita no campo de preço ("R$ 299,90", " 3.500 ") e usa o
    `parser` do núcleo (alerts.parse_price), que não aceita espaços internos."""
    cleaned = "".join((text or "").split())
    if not cleaned:
        return None
    return parser(cleaned)


def price_to_input(value: float | None) -> str:
    """Preço sugerido no formato que o usuário digitaria: 1234.5 -> '1234,50'."""
    if value is None:
        return ""
    return f"{value:.2f}".replace(".", ",")


# ------------------------------------------------------------------ cartões
@dataclass
class CardValues:
    title: str
    min_price: str
    avg_price: str
    max_price: str
    count: str
    last_price: str
    min_where: str


def card_values(window) -> CardValues:
    """Converte um history.WindowSummary em textos prontos para o cartão."""
    count = window.count or 0
    where = EMPTY
    mo = getattr(window, "min_offer", None)
    if mo is not None:
        where = f"{mo.chat_title} · {to_local(mo.posted_at).strftime('%d/%m %H:%M')}"
    return CardValues(
        title=window.label,
        min_price=fmt_money(window.min_price),
        avg_price=fmt_money(window.avg_price),
        max_price=fmt_money(window.max_price),
        count=fmt_count(count) if count else "nenhuma oferta",
        last_price=fmt_money(window.last_price),
        min_where=where,
    )


# ------------------------------------------------------------------ gráfico
@dataclass
class ChartData:
    times: list[datetime]                 # todas as ofertas (horário local)
    prices: list[float]
    daily: list[tuple[datetime, float]]   # mínimo diário (meio-dia local de cada dia)
    lowest: tuple[datetime, float] | None
    average: float | None

    @property
    def empty(self) -> bool:
        return not self.prices


def daily_minimum(offers: Iterable[OfferLike], tz: ZoneInfo = TZ) -> list[tuple[date, float]]:
    """Menor preço de cada dia (no fuso `tz`), em ordem cronológica."""
    mins: dict[date, float] = {}
    for o in offers:
        d = to_local(o.posted_at).astimezone(tz).date()
        if d not in mins or o.price < mins[d]:
            mins[d] = o.price
    return sorted(mins.items())


def build_chart_data(offers: Iterable[OfferLike], tz: ZoneInfo = TZ) -> ChartData:
    items = sorted(offers, key=lambda o: o.posted_at)
    times = [to_local(o.posted_at).astimezone(tz) for o in items]
    prices = [float(o.price) for o in items]
    daily = [(datetime(d.year, d.month, d.day, 12, tzinfo=tz), p)
             for d, p in daily_minimum(items, tz)]
    lowest = None
    if items:
        i = min(range(len(prices)), key=lambda k: (prices[k], -times[k].timestamp()))
        lowest = (times[i], prices[i])
    average = sum(prices) / len(prices) if prices else None
    return ChartData(times, prices, daily, lowest, average)


# ------------------------------------------------------------------ tabela
@dataclass
class OfferRow:
    date: str
    price: str
    title: str
    group: str
    link: str
    sort_ts: float
    sort_price: float


def offer_rows(offers: Iterable[OfferLike]) -> list[OfferRow]:
    """Linhas da tabela, mais recentes primeiro."""
    rows = [OfferRow(
        date=fmt_datetime(o.posted_at), price=fmt_brl(o.price),
        title=" ".join((o.title or "").split()), group=o.chat_title or "",
        link=o.link or "", sort_ts=to_local(o.posted_at).timestamp(), sort_price=o.price)
        for o in offers]
    rows.sort(key=lambda r: r.sort_ts, reverse=True)
    return rows


# ------------------------------------------------------------------ status
STATE_LABELS: dict[str, str] = {
    "parado": "Parado",
    "conectando": "Conectando…",
    "aguardando_login": "Aguardando login",
    "conectado": "Conectado",
    "sincronizando": "Sincronizando",
    "erro": "Erro",
}
RUNNING_STATES = {"conectando", "aguardando_login", "conectado", "sincronizando"}


def state_text(state: str, detail: str = "") -> str:
    label = STATE_LABELS.get(state, state)
    return f"{label} — {detail}" if detail else label


def stats_text(stats: dict | None) -> str:
    if not stats:
        return "Sem dados ainda"
    total = int(stats.get("total_offers") or 0)
    groups = int(stats.get("groups") or 0)
    last = stats.get("last_offer_at")
    return (f"{fmt_int(total)} ofertas · {groups} {'grupo' if groups == 1 else 'grupos'}"
            f" · última: {fmt_datetime(last) if last else EMPTY}")


class LogBuffer:
    """Mantém as últimas N linhas de log."""

    def __init__(self, maxlen: int = LOG_MAX_LINES):
        self._lines: deque[str] = deque(maxlen=maxlen)

    def add(self, line: str) -> None:
        for part in str(line).splitlines() or [""]:
            self._lines.append(part)

    @property
    def lines(self) -> list[str]:
        return list(self._lines)

    def text(self) -> str:
        return "\n".join(self._lines)

    def __len__(self) -> int:
        return len(self._lines)


# ------------------------------------------------------------------ radar de preços
@dataclass
class OfferBadge:
    text: str
    kind: str  # "success" | "warning" | "danger" | "info" | "neutral"


@dataclass
class RadarKpi:
    label: str
    value: str
    subtitle: str
    tone: str = "neutral"  # "neutral" | "accent" | "success" | "warning"


def compute_discount_pct(price: float, ref_price: float | None) -> float | None:
    """Percentual de desconto positivo em relação ao `ref_price` (ex.: 25.0 para -25%)."""
    if ref_price is None or ref_price <= 0 or price <= 0 or price >= ref_price:
        return None
    return round((1.0 - price / ref_price) * 100.0, 1)


def fmt_discount(pct: float | None) -> str:
    """Formata percentual de desconto como '-25%' ou '' quando ausente."""
    if pct is None or pct <= 0:
        return ""
    return f"-{round(pct)}%"


def classify_offer_badges(
    price: float,
    avg_price: float | None = None,
    min_price: float | None = None,
    target_price: float | None = None,
) -> list[OfferBadge]:
    """Classifica uma oferta com selos visuais ('-XX%', 'Menor Histórico', 'Abaixo do Alvo')."""
    badges: list[OfferBadge] = []
    pct = compute_discount_pct(price, avg_price)
    if pct is not None and pct >= 5.0:
        kind = "success" if pct >= 20.0 else "warning"
        badges.append(OfferBadge(fmt_discount(pct), kind))
    if min_price is not None and price <= min_price:
        badges.append(OfferBadge("Menor Histórico", "info"))
    if target_price is not None and price <= target_price:
        badges.append(OfferBadge("Abaixo do Alvo", "success"))
    return badges


def compute_radar_kpis(
    offers: Iterable[OfferLike],
    *,
    total_all: int | None = None,
    avg_ref_price: float | None = None,
    min_historical_price: float | None = None,
    target_price: float | None = None,
    discount_threshold_pct: float = 10.0,
) -> list[RadarKpi]:
    """Calcula os 4 cartões KPI do Radar de Preços a partir das ofertas."""
    items = list(offers)
    count = len(items)
    prices = [float(o.price) for o in items if getattr(o, "price", None) is not None]
    ref_avg = avg_ref_price if avg_ref_price is not None else (
        sum(prices) / len(prices) if prices else None
    )
    hist_min = min_historical_price if min_historical_price is not None else (
        min(prices) if prices else None
    )

    discounts: list[float] = []
    on_sale_count = 0
    for p in prices:
        d = compute_discount_pct(p, ref_avg)
        if d is not None and d > 0:
            discounts.append(d)
        is_disc = d is not None and d >= discount_threshold_pct
        is_target = target_price is not None and p <= target_price
        if is_disc or is_target:
            on_sale_count += 1

    avg_disc = (sum(discounts) / len(discounts)) if discounts else None
    groups_count = len({
        getattr(o, "chat_title", "") or ""
        for o in items
        if getattr(o, "chat_title", "")
    })

    total_display = total_all if total_all is not None else count
    total_sub = (
        f"{fmt_count(count)} no filtro · {groups_count} {'grupo' if groups_count == 1 else 'grupos'}"
        if count else "nenhuma oferta"
    )
    sale_sub = (
        f"≥ {round(discount_threshold_pct)}% abaixo da média"
        if count else "sem dados"
    )
    min_sub = f"média {fmt_money(ref_avg)}" if ref_avg is not None else "sem dados"
    disc_val = f"-{round(avg_disc)}%" if avg_disc is not None else EMPTY
    disc_sub = f"em {fmt_count(len(discounts))}" if discounts else "sem descontos"

    return [
        RadarKpi("Total de Ofertas", fmt_int(total_display), total_sub, tone="accent"),
        RadarKpi("Em Oferta", fmt_int(on_sale_count), sale_sub,
                 tone="success" if on_sale_count > 0 else "neutral"),
        RadarKpi("Menor Preço Histórico", fmt_money(hist_min), min_sub,
                 tone="success" if hist_min is not None else "neutral"),
        RadarKpi("Desconto Médio", disc_val, disc_sub,
                 tone="warning" if avg_disc is not None and avg_disc >= 15 else "neutral"),
    ]


def _normalize_key(value: str) -> str:
    return (value or "").strip().lower()


def filter_offers(
    offers: Iterable[OfferLike],
    *,
    mode: str = "all",
    avg_price: float | None = None,
    min_price: float | None = None,
    target_price: float | None = None,
    discount_threshold_pct: float = 10.0,
) -> list[OfferLike]:
    """Filtra ofertas por modo rápido ('all', 'on_sale', 'lowest', 'below_target')."""
    items = list(offers)
    key = _normalize_key(mode)
    if key in ("", "all", "todos"):
        return items
    if key in ("on_sale", "em_oferta", "em oferta"):
        ref = avg_price if avg_price is not None else (
            sum(o.price for o in items) / len(items) if items else None
        )
        return [
            o for o in items
            if (d := compute_discount_pct(o.price, ref)) is not None
            and d >= discount_threshold_pct
        ]
    if key in ("lowest", "menor_historico", "menor histórico", "menor historico"):
        ref_min = min_price if min_price is not None else (
            min(o.price for o in items) if items else None
        )
        if ref_min is None:
            return []
        return [o for o in items if o.price <= ref_min]
    if key in ("below_target", "abaixo_do_alvo", "abaixo do alvo"):
        if target_price is None:
            return []
        return [o for o in items if o.price <= target_price]
    return items


def sort_offers(
    offers: Iterable[OfferLike],
    *,
    by: str = "recent",
    avg_price: float | None = None,
) -> list[OfferLike]:
    """Ordena ofertas por 'recent', 'price_asc' ou 'discount_desc'."""
    items = list(offers)
    key = _normalize_key(by)
    if key in ("price_asc", "menor_preco", "menor preço", "menor preco"):
        return sorted(items, key=lambda o: (o.price, -to_local(o.posted_at).timestamp()))
    if key in ("discount_desc", "maior_desconto", "maior desconto"):
        ref = avg_price if avg_price is not None else (
            sum(o.price for o in items) / len(items) if items else None
        )
        return sorted(
            items,
            key=lambda o: (
                -(compute_discount_pct(o.price, ref) or 0.0),
                o.price,
                -to_local(o.posted_at).timestamp(),
            ),
        )
    return sorted(items, key=lambda o: to_local(o.posted_at).timestamp(), reverse=True)
