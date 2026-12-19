"""Alertas de preço: comandos (/alerta, /alertas, /remover, /testealerta) e checagem
de novas ofertas, com envio pelo notifier (bot do Telegram, ou WhatsApp).

Regra de correspondência (match) de uma oferta com um alerta:
  * Todos os termos de `query_norm` precisam aparecer como PALAVRA INTEIRA no título
    normalizado da oferta (ex.: "pro" não casa com "produto").
  * Termos que misturam números e letras também casam separados: "128gb" casa com
    "128 gb" e vice-versa ("128 gb" na busca casa com "128gb" no título).
  * Se o título não casar, tenta-se os primeiros ~300 caracteres do texto original da
    mensagem (fallback), pois às vezes o parser extrai um título curto/incompleto.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
from datetime import datetime, timedelta, timezone

import db
import notifier
from text_utils import fmt_brl, md_safe, normalize, terms

log = logging.getLogger(__name__)

RAW_FALLBACK_CHARS = 300
REPOST_DEDUP_WINDOW = timedelta(hours=12)  # mesma promoção repostada em outros grupos
WHATSAPP_MAX = notifier.MAX_LEN_CALLMEBOT  # (legado)

HELP_TEXT = (
    "🔔 Alertas de preço (aviso no seu bot do Telegram):\n"
    "/alerta <produto> <preço> — cria um alerta; o preço é o final da mensagem.\n"
    "   Ex.: /alerta iphone 15 128gb 3500\n"
    "   Ex.: /alerta air fryer mondial R$ 299,90\n"
    "   Preço aceita: 3500, 3.500, 3500,00, R$ 3.499,90\n"
    "/alertas — lista os alertas ativos\n"
    "/remover <id> — desativa um alerta (veja o id em /alertas)\n"
    "/testealerta — envia uma notificação de teste"
)

_CMD_RE = re.compile(r"^/(\w+)(?:@\w+)?(?:\s+(.*))?$", re.S)
_PRICE_TOKEN_RE = re.compile(r"^(?:r\$)?(\d[\d.,]*)$", re.I)


# ------------------------------------------------------------------ preço
def parse_price(token: str) -> float | None:
    """Converte '3500', '3.500', '3500,00', '3.499,90', 'R$299,90', '299.90' em float."""
    m = _PRICE_TOKEN_RE.match(token.strip())
    if not m:
        return None
    s = m.group(1).rstrip(".,")
    if not s:
        return None
    if "," in s:
        # formato BR: ponto = milhar, vírgula = decimal
        if s.count(",") > 1:
            return None
        inteiro, dec = s.split(",")
        if len(dec) > 2 or (inteiro and not re.fullmatch(r"\d{1,3}(\.\d{3})*|\d+", inteiro)):
            return None
        s = inteiro.replace(".", "") + "." + (dec or "0")
    elif "." in s:
        partes = s.split(".")
        if all(len(p) == 3 for p in partes[1:]) and 1 <= len(partes[0]) <= 3:
            s = "".join(partes)                      # 3.500 / 1.299.000 -> milhar
        elif len(partes) == 2 and 1 <= len(partes[1]) <= 2:
            pass                                     # 299.90 -> decimal
        else:
            return None
    try:
        value = float(s)
    except ValueError:
        return None
    return value if value > 0 else None


def split_query_price(args: str) -> tuple[str, float] | None:
    """'iphone 15 128gb R$ 3.499,90' -> ('iphone 15 128gb', 3499.9)."""
    tokens = args.split()
    if len(tokens) < 2:
        return None
    price = parse_price(tokens[-1])
    if price is None:
        return None
    rest = tokens[:-1]
    if rest and rest[-1].lower() in ("r$", "rs", "r$:"):
        rest = rest[:-1]
    if rest and rest[-1].lower() in ("por", "ate", "até"):
        rest = rest[:-1]
    query = " ".join(rest).strip()
    if not terms(query):
        return None
    return query, price


# ------------------------------------------------------------------ match
def _split_alnum(term: str) -> str:
    """'128gb' -> '128 gb'; 'ps5' -> 'ps 5'."""
    return re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", term)


def _contains_term(term: str, text_norm: str) -> bool:
    padded = f" {text_norm} "
    if f" {term} " in padded:
        return True
    split = _split_alnum(term)
    if split != term and f" {split} " in padded:
        return True
    # título com "128gb" grudado e busca "128 gb" já é tratado em matches() (bigramas)
    return False


def _match_text(query_terms: list[str], text_norm: str) -> bool:
    if not query_terms or not text_norm:
        return False
    # versão do texto com números/letras separados, para casar "128 gb" com "128gb"
    text_split = _split_alnum(text_norm)
    return all(_contains_term(t, text_norm) or _contains_term(t, text_split)
               for t in query_terms)


def matches(query_norm: str, title: str, raw_text: str = "") -> bool:
    """True se a oferta corresponde ao alerta (título; fallback: início do texto bruto)."""
    query_terms = query_norm.split()
    if _match_text(query_terms, normalize(title or "")):
        return True
    return _match_text(query_terms, normalize((raw_text or "")[:RAW_FALLBACK_CHARS]))


# ------------------------------------------------------------------ API (GUI)
def create_alert(query: str, target_price: float) -> int:
    """Cria um alerta (mesma normalização do /alerta) e retorna o id.

    Lança ValueError se a query estiver vazia ou o preço for <= 0.
    """
    query = " ".join((query or "").split())
    query_norm = " ".join(terms(query))
    if not query_norm:
        raise ValueError("Informe o nome do produto.")
    try:
        target = float(target_price)
    except (TypeError, ValueError):
        raise ValueError("Preço inválido.") from None
    if not math.isfinite(target) or target <= 0:
        raise ValueError("O preço precisa ser maior que zero.")
    return db.add_alert(query, query_norm, target)


# ------------------------------------------------------------------ comandos
async def handle_command(text: str) -> str | None:
    """Trata comandos de alerta. Retorna a resposta (pt-BR) ou None se não for comando daqui."""
    m = _CMD_RE.match((text or "").strip())
    if not m:
        return None
    cmd = m.group(1).lower()
    args = (m.group(2) or "").strip()
    # Os comandos síncronos acessam o banco: rodam fora do event loop do Telegram (uma
    # busca longa da GUI segurando db._lock não pode travar o loop).
    try:
        if cmd == "alerta":
            return await asyncio.to_thread(_cmd_alerta, args)
        if cmd == "alertas":
            return await asyncio.to_thread(_cmd_alertas)
        if cmd == "remover":
            return await asyncio.to_thread(_cmd_remover, args)
        if cmd in ("testealerta", "testewhats"):
            return await _cmd_testewhats()
    except Exception:  # noqa: BLE001
        log.exception("Erro ao processar comando %r", text)
        return "❌ Erro interno ao processar o comando. Veja o log."
    return None


def _cmd_alerta(args: str) -> str:
    parsed = split_query_price(args)
    if parsed is None:
        return ("❌ Formato: /alerta <produto> <preço>\n"
                "Ex.: /alerta iphone 15 128gb 3500\n"
                "Ex.: /alerta air fryer mondial R$ 299,90")
    query, target = parsed
    query_norm = " ".join(terms(query))
    alert_id = db.add_alert(query, query_norm, target)
    lines = [f"✅ Alerta #{alert_id} criado: \"{md_safe(query)}\" até {fmt_brl(target)}.",
             "Você será avisado no WhatsApp quando aparecer uma oferta nesse valor."]

    since = datetime.now(timezone.utc) - timedelta(hours=24)
    found = [o for o in db.search_offers([], since)
             if o.price <= target and matches(query_norm, o.title, o.raw_text)]
    if found:
        found.sort(key=lambda o: o.price)
        lines.append("")
        lines.append(f"ℹ️ Já há {len(found)} oferta(s) nas últimas 24h dentro do alvo:")
        for o in found[:5]:
            item = f"• {fmt_brl(o.price)} — {md_safe(o.title[:80])} ({md_safe(o.chat_title)})"
            if o.link:
                item += f"\n  {o.link}"  # URL crua, em linha própria, fora de markdown
            lines.append(item)
        if len(found) > 5:
            lines.append(f"… e mais {len(found) - 5}.")
    return "\n".join(lines)


def _cmd_alertas() -> str:
    alerts = db.list_alerts(active_only=True)
    if not alerts:
        return "Nenhum alerta ativo. Crie um com /alerta <produto> <preço>."
    lines = ["🔔 Alertas ativos:"]
    for a in alerts:
        lines.append(f"#{a.id} — {md_safe(a.query)} — até {fmt_brl(a.target_price)}")
    lines.append("\nPara remover: /remover <id>")
    return "\n".join(lines)


def _cmd_remover(args: str) -> str:
    m = re.fullmatch(r"#?(\d+)", args.strip())
    if not m:
        return "❌ Formato: /remover <id>  (veja os ids em /alertas)"
    alert_id = int(m.group(1))
    active_ids = {a.id for a in db.list_alerts(active_only=True)}
    if alert_id not in active_ids:
        return f"❌ Alerta #{alert_id} não encontrado (ou já removido)."
    db.deactivate_alert(alert_id)
    return f"🗑️ Alerta #{alert_id} removido."


async def _cmd_testewhats() -> str:
    ok = await notifier.send_notification(
        "✅ Teste do bot de ofertas: se você recebeu esta mensagem, os alertas estão funcionando!")
    if ok:
        return f"✅ Notificação de teste enviada (via {notifier.backend()})."
    return ("❌ Falha ao enviar a notificação de teste. Verifique NOTIFY_BACKEND e as chaves "
            "no .env (TELEGRAM_BOT_TOKEN, ou CALLMEBOT_APIKEY / TWILIO_*), e veja o bot.log.")


# ------------------------------------------------------------------ ofertas
def build_message(query: str, target: float, title: str, price: float, link: str | None,
                  chat_title: str, raw_text: str, max_len: int | None = None) -> str:
    if max_len is None:
        max_len = notifier.max_len()
    head = [
        f"🔔 Alerta de preço: {query}",
        f"📦 {title.strip()[:200]}",
        f"💰 {fmt_brl(price)} (alvo: {fmt_brl(target)})",
        f"👥 Grupo: {chat_title}",
    ]
    if link:
        head.append(f"🔗 {link}")
    msg = "\n".join(head)
    raw = (raw_text or "").strip()
    if raw:
        prefix = "\n\n📝 Mensagem original:\n"
        budget = max_len - len(msg) - len(prefix)
        if budget >= 40:
            if len(raw) > budget:
                raw = raw[: budget - 1].rstrip() + "…"
            msg += prefix + raw
    return msg[:max_len]


async def check_offer(offer_id: int, title: str, price: float, link: str | None,
                      chat_title: str, raw_text: str) -> None:
    """Verifica a oferta contra os alertas ativos e notifica quando bater. Nunca levanta.

    Acessos ao banco rodam em asyncio.to_thread (não travam o event loop do Telegram)."""
    try:
        alerts = await asyncio.to_thread(db.list_alerts, True)
    except Exception:  # noqa: BLE001
        log.exception("Erro ao listar alertas")
        return
    title_norm = normalize(title or "")
    for a in alerts:
        try:
            if price is None or price > a.target_price:
                continue
            query_norm = a.query_norm or " ".join(terms(a.query))
            if not matches(query_norm, title, raw_text):
                continue
            # Checagem de repost + registro do hit numa única chamada (um único lock no
            # banco): atômico mesmo rodando fora do event loop. Registra ANTES de enviar
            # (evita envio duplo concorrente); desfaz se o envio falhar.
            since = datetime.now(timezone.utc) - REPOST_DEDUP_WINDOW
            if not await asyncio.to_thread(db.claim_alert_hit, a.id, offer_id, title_norm,
                                           price, since):
                log.info("Alerta #%s: oferta %s ignorada (mesma promoção/oferta já avisada "
                         "nas últimas %dh)", a.id, offer_id,
                         int(REPOST_DEDUP_WINDOW.total_seconds() // 3600))
                continue
            ok = False
            try:
                msg = build_message(a.query, a.target_price, title, price, link, chat_title,
                                    raw_text)
                ok = await notifier.send_notification(msg)
            finally:
                if not ok:
                    await asyncio.to_thread(db.delete_alert_hit, a.id, offer_id)
            log.info("Alerta #%s disparou para oferta %s (%s) — notificação %s",
                     a.id, offer_id, fmt_brl(price), "enviado" if ok else "FALHOU")
        except Exception:  # noqa: BLE001
            log.exception("Erro ao checar alerta #%s para oferta %s", a.id, offer_id)
