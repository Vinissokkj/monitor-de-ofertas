"""Userbot do Telegram: lê ofertas dos grupos/canais, guarda no banco e responde comandos.

Os comandos são enviados pelo próprio usuário nas "Mensagens Salvas" (Saved Messages).
Primeira execução: o Telethon pede telefone e código de login no console.
"""
from __future__ import annotations

import asyncio
import logging
import logging.handlers
import sys
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.tl.custom.message import Message
from telethon.tl.types import MessageEntityTextUrl
from telethon.utils import get_display_name

from monitor import alerts, config, db, notifier
from monitor import parser as offer_parser
from monitor.history import price_history
from monitor.text_utils import normalize

BOT_PREFIX = "🤖 "
MAX_MSG_LEN = 4000
HEARTBEAT_SECONDS = 60
INCREMENTAL_MARGIN = timedelta(minutes=5)
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 3

# Opções do TelegramClient: os padrões do Telethon (connection_retries=5, retry_delay=1)
# desistem após ~5 s sem rede e o monitor morre; aqui ele tenta reconectar para sempre.
CLIENT_KWARGS = {
    "connection_retries": None,  # None = tenta para sempre
    "retry_delay": 5,
    "auto_reconnect": True,
    "request_retries": 5,
}

HELP_TEXT = (
    "**Bot de ofertas — comandos**\n"
    "Envie os comandos aqui nas Mensagens Salvas.\n\n"
    "• Digite o nome de um produto (ex.: air fryer) para ver o histórico de preços\n"
    "• /preco <produto> — histórico de preços (24h, 7 e 30 dias)\n"
    "• /ajuda — mostra esta ajuda\n"
)

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ setup
def setup_logging() -> None:
    """Log no console (se houver) e em BASE_DIR/bot.log (rotativo: 2 MB x 3 backups).

    Se o bot.log não puder ser aberto (pasta sem permissão, arquivo bloqueado), segue só
    com o console em vez de derrubar o programa."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # console do Windows
        except (AttributeError, ValueError):
            pass
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    file_error: OSError | None = None
    log_path = config.BASE_DIR / "bot.log"
    try:
        handlers.append(logging.handlers.RotatingFileHandler(
            log_path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"))
    except OSError as e:
        file_error = e
    if not handlers:
        handlers.append(logging.NullHandler())
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=handlers)
    logging.getLogger("telethon").setLevel(logging.WARNING)
    if file_error is not None:
        log.warning("Não foi possível abrir %s (%s); log só no console.", log_path, file_error)


def make_client() -> TelegramClient:
    """TelegramClient da conta do usuário com reconexão automática (CLIENT_KWARGS)."""
    from monitor.service import _ensure_valid_telethon_session  # import tardio: service importa main
    _ensure_valid_telethon_session(config.TELEGRAM_SESSION)
    return TelegramClient(config.TELEGRAM_SESSION, config.TELEGRAM_API_ID,
                          config.TELEGRAM_API_HASH, **CLIENT_KWARGS)


def full_help() -> str:
    return HELP_TEXT + "\n" + alerts.HELP_TEXT


# ------------------------------------------------------------------ ofertas
def message_urls(message: Message) -> list[str]:
    """URLs ocultas: links em texto (entidades) e botões de URL."""
    urls: list[str] = []
    for ent in message.entities or []:
        if isinstance(ent, MessageEntityTextUrl):
            urls.append(ent.url)
    for row in getattr(message.reply_markup, "rows", None) or []:
        urls += [b.url for b in getattr(row, "buttons", []) if isinstance(getattr(b, "url", None), str)]
    return urls


async def _store_message(message: Message, chat_title: str, text: str, parsed: int) -> None:
    """Guarda a mensagem (com ou sem oferta) na tabela messages; erro só vai para o log."""
    try:
        await asyncio.to_thread(
            db.insert_message, chat_id=message.chat_id, message_id=message.id,
            chat_title=chat_title, posted_at=message.date, text=text, parsed_count=parsed)
    except Exception:
        log.exception("Erro ao guardar a mensagem %s de %s", message.id, chat_title)


async def process_message_stats(message: Message, chat_title: str,
                                live: bool) -> tuple[int, int, bool]:
    """Extrai e grava as ofertas de uma mensagem e guarda a mensagem em `messages`.
    Retorna (ofertas novas, ofertas extraídas, tinha texto)."""
    text = message.raw_text or ""
    if not text.strip():
        return 0, 0, False
    offers = offer_parser.extract_offers(text)
    await _store_message(message, chat_title, text, len(offers))
    if not offers:
        return 0, 0, True
    hidden = message_urls(message)
    multi = len(offers) > 1
    new = 0
    for offer in offers:
        link = offer.link or (hidden[0] if hidden else None)
        offer_id = await asyncio.to_thread(
            db.insert_offer,
            chat_id=message.chat_id, chat_title=chat_title, message_id=message.id,
            posted_at=message.date, title=offer.title, title_norm=normalize(offer.title),
            price=offer.price, link=link, raw_text=text,
            search_norm=db.build_search_norm(offer.title, text, multi),
        )
        if offer_id is None:
            continue
        new += 1
        if live:
            await alerts.check_offer(offer_id, offer.title, offer.price, link, chat_title, text)
    return new, len(offers), True


async def process_message(message: Message, chat_title: str, live: bool) -> int:
    """Extrai e grava as ofertas de uma mensagem. Retorna quantas eram novas."""
    return (await process_message_stats(message, chat_title, live))[0]


# ------------------------------------------------------------------ backfill
def backfill_cutoff(now: datetime) -> datetime:
    """Primeira vez: BACKFILL_DAYS. Depois: desde o último momento visto."""
    last_seen = db.get_meta("last_seen")
    if db.get_meta("backfill_done") and last_seen:
        try:
            return datetime.fromisoformat(last_seen) - INCREMENTAL_MARGIN
        except ValueError:
            log.warning("last_seen inválido no banco: %r", last_seen)
    return now - timedelta(days=config.BACKFILL_DAYS)


async def backfill_dialog(client: TelegramClient, dialog, cutoff: datetime) -> int:
    title = get_display_name(dialog.entity) or str(dialog.id)
    new = read = with_text = parsed_offers = no_price = 0
    async for message in client.iter_messages(dialog.entity, offset_date=None, reverse=False):
        if message.date < cutoff:
            break
        read += 1
        try:
            n_new, n_parsed, has_text = await process_message_stats(message, title, live=False)
        except Exception:
            log.exception("Erro processando mensagem %s de %s", message.id, title)
            continue
        new += n_new
        parsed_offers += n_parsed
        if has_text:
            with_text += 1
            if not n_parsed:
                no_price += 1
    log.info("Grupo %s: %d mensagens lidas (%d com texto), %d ofertas (%d sem preço "
             "reconhecido), %d novas", title, read, with_text, parsed_offers, no_price, new)
    return new


async def backfill_dialog_retrying(client: TelegramClient, dialog,
                                   cutoff: datetime) -> tuple[int, bool]:
    """Retorna (ofertas novas, sucesso). sucesso=False se o diálogo falhou ou se as
    tentativas após FloodWait se esgotaram."""
    for _ in range(3):
        try:
            return await backfill_dialog(client, dialog, cutoff), True
        except FloodWaitError as e:
            log.warning("FloodWait de %ss no backfill de %s; aguardando...", e.seconds, dialog.name)
            await asyncio.sleep(e.seconds + 1)
        except Exception:
            log.exception("Falha no backfill de %s", dialog.name)
            return 0, False
    log.warning("Backfill de %s: tentativas esgotadas após FloodWait", dialog.name)
    return 0, False


class BackfillState:
    done = False  # backfill desta execução terminou (libera atualizar last_seen)


ProgressCallback = Callable[[int, int], None]
NewOffersCallback = Callable[[int], None]


def _safe_call(callback: Callable | None, *args) -> None:
    """Chama um callback opcional sem deixar exceção escapar."""
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        log.exception("Erro no callback %r", callback)


async def run_backfill(client: TelegramClient, progress: ProgressCallback | None = None,
                       on_new_offers: NewOffersCallback | None = None) -> None:
    """Lê o histórico dos grupos/canais. `progress(i, n)` é chamado antes de cada grupo
    (1..n); `on_new_offers(k)` quando um grupo trouxe k ofertas novas."""
    started = datetime.now(UTC)
    cutoff = await asyncio.to_thread(backfill_cutoff, started)
    log.info("Backfill iniciado: mensagens desde %s", cutoff.isoformat())
    total = 0
    failed: list[str] = []
    try:
        dialogs = [d async for d in client.iter_dialogs() if d.is_group or d.is_channel]
        for i, dialog in enumerate(dialogs, 1):
            _safe_call(progress, i, len(dialogs))
            n, ok = await backfill_dialog_retrying(client, dialog, cutoff)
            total += n
            if not ok:
                failed.append(str(dialog.name))
            if n:
                log.info("Backfill %s: %d ofertas novas", dialog.name, n)
                _safe_call(on_new_offers, n)
            await asyncio.sleep(0.5)
    except Exception:
        log.exception("Backfill interrompido")
        return
    if failed:
        # Não avança last_seen/backfill_done: a próxima execução relê o mesmo período.
        log.warning("Backfill incompleto (%d ofertas novas): falha em %d grupo(s): %s. "
                    "O período será lido de novo na próxima inicialização.",
                    total, len(failed), ", ".join(failed))
        return
    if not await asyncio.to_thread(db.get_meta, "backfill_done"):
        await asyncio.to_thread(db.set_meta, "backfill_done", started.isoformat())
    await asyncio.to_thread(db.set_meta, "last_seen", started.isoformat())
    BackfillState.done = True
    log.info("Backfill concluído: %d ofertas novas", total)


async def heartbeat() -> None:
    """Atualiza last_seen periodicamente (só depois que o backfill terminou)."""
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        if BackfillState.done:
            try:
                await asyncio.to_thread(db.set_meta, "last_seen",
                                        datetime.now(UTC).isoformat())
            except Exception:
                log.exception("Erro ao salvar last_seen")


# ------------------------------------------------------------------ comandos
async def build_reply(text: str) -> str:
    text = text.strip()
    if not text.startswith("/"):
        return await asyncio.to_thread(price_history, text)
    parts = text.split(None, 1)  # aceita espaço OU quebra de linha após o comando
    cmd = parts[0].lower().split("@")[0]
    arg = parts[1] if len(parts) > 1 else ""
    if cmd in ("/ajuda", "/start", "/help"):
        return full_help()
    if cmd in ("/preco", "/preço"):
        if not arg.strip():
            return "Uso: /preco <produto>  (ex.: /preco air fryer)"
        return await asyncio.to_thread(price_history, arg)
    reply = await alerts.handle_command(text)
    if reply is not None:
        return reply
    return "Comando não reconhecido.\n\n" + full_help()


def split_text(text: str, size: int = MAX_MSG_LEN) -> list[str]:
    chunks: list[str] = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > 0 else size
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return chunks + [text] if text else chunks


class SavedMessagesBot:
    """Responde comandos nas Mensagens Salvas sem entrar em loop com as próprias respostas."""

    MAX_SENT_IDS = 500

    def __init__(self) -> None:
        self.sent_ids: set[int] = set()
        self._sent_order: deque[int] = deque()

    def remember_sent(self, msg_id: int) -> None:
        """Guarda ids das próprias respostas (limitado aos MAX_SENT_IDS mais recentes)."""
        if msg_id in self.sent_ids:
            return
        self.sent_ids.add(msg_id)
        self._sent_order.append(msg_id)
        while len(self._sent_order) > self.MAX_SENT_IDS:
            self.sent_ids.discard(self._sent_order.popleft())

    def should_ignore(self, message: Message) -> bool:
        text = message.raw_text or ""
        return (message.id in self.sent_ids or not text.strip()
                or text.startswith(BOT_PREFIX.strip()) or message.fwd_from is not None)

    async def reply(self, event: events.NewMessage.Event, text: str) -> None:
        for chunk in split_text(BOT_PREFIX + text):
            if not chunk.startswith(BOT_PREFIX.strip()):
                chunk = BOT_PREFIX + chunk
            sent = await event.respond(chunk, parse_mode="md", link_preview=False)
            self.remember_sent(sent.id)

    async def handle(self, event: events.NewMessage.Event) -> None:
        if self.should_ignore(event.message):
            return
        try:
            reply = await build_reply(event.message.raw_text)
        except Exception:
            log.exception("Erro ao processar comando: %r", event.message.raw_text)
            reply = "Ocorreu um erro ao processar seu pedido. Veja o bot.log."
        try:
            await self.reply(event, reply)
        except Exception:
            log.exception("Erro ao enviar resposta")


# ------------------------------------------------------------------ main
class ChatTitles:
    def __init__(self) -> None:
        self._cache: dict[int, str] = {}

    async def get(self, event: events.NewMessage.Event) -> str:
        if event.chat_id not in self._cache:
            chat = await event.get_chat()
            self._cache[event.chat_id] = get_display_name(chat) or str(event.chat_id)
        return self._cache[event.chat_id]


def register_handlers(client: TelegramClient,
                      on_new_offers: NewOffersCallback | None = None) -> None:
    titles = ChatTitles()
    saved = SavedMessagesBot()

    @client.on(events.NewMessage(incoming=True))
    async def on_group_message(event: events.NewMessage.Event) -> None:
        if not (event.is_group or event.is_channel):
            return
        try:
            n = await process_message(event.message, await titles.get(event), live=True)
            if n:
                log.info("%d oferta(s) nova(s) em %s", n, await titles.get(event))
                _safe_call(on_new_offers, n)
        except Exception:
            log.exception("Erro processando mensagem ao vivo %s", event.message.id)

    @client.on(events.NewMessage(chats="me"))
    async def on_saved_message(event: events.NewMessage.Event) -> None:
        await saved.handle(event)


async def ensure_notify_bot_started(client: TelegramClient) -> None:
    """Manda /start ao bot de notificações a partir da sua conta (uma vez por bot).

    Um bot do Telegram só pode mandar mensagem para quem já iniciou conversa com ele;
    como o userbot controla a sua conta, fazemos isso automaticamente.
    """
    if not (config.TELEGRAM_BOT_TOKEN or "").strip():
        return
    info = await asyncio.to_thread(notifier.telegram_call, "getMe")
    username = (info or {}).get("username")
    if not username:
        log.error("Não consegui validar TELEGRAM_BOT_TOKEN (veja o erro acima). "
                  "Alertas não serão enviados.")
        return
    if await asyncio.to_thread(db.get_meta, "notify_bot_started") == username:
        log.info("Alertas serão enviados pelo bot @%s.", username)
        return
    try:
        await client.send_message(username, "/start")
        await asyncio.to_thread(db.set_meta, "notify_bot_started", username)
        log.info("Conversa iniciada com @%s — os alertas chegarão por ele.", username)
    except Exception:
        log.exception("Falha ao iniciar conversa com @%s. Abra o bot no Telegram e toque "
                      "em INICIAR manualmente.", username)


BOT_TOKEN_AS_PHONE_MSG = ("Isso parece um token de bot. Aqui vai o seu número de telefone; "
                          "o token fica no .env (TELEGRAM_BOT_TOKEN).")
INVALID_PHONE_MSG = ("Número inválido. Use o formato +5521999999999 (ou só DDD + número, "
                     "ex.: 21999999999, para números do Brasil).")
BOT_SESSION_MSG = ("A sessão foi aberta com um TOKEN DE BOT, mas este programa precisa "
                   "da SUA conta. Entre de novo com o seu telefone (+55...).")
NOT_CONFIGURED_MSG = "Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no arquivo .env"


def looks_like_bot_token(value: str) -> bool:
    return ":" in (value or "")


def normalize_phone(value: str) -> str | None:
    """Telefone em formato internacional (+DDI...), ou None se inválido (ou token de bot).

    '+55 (21) 99999-9999' -> '+5521999999999'. Sem '+': 10–11 dígitos são um número do
    Brasil sem DDI (DDD + número) -> '+55' na frente ('21999999999' -> '+5521999999999';
    '021999999999' também, sem o 0 de operadora); '00' na frente = prefixo internacional;
    12–15 dígitos = número que já inclui o DDI ('5521999999999')."""
    if looks_like_bot_token(value):
        return None
    text = (value or "").strip()
    digits = "".join(c for c in text if c.isdigit())
    if text.startswith("+"):
        return "+" + digits if 10 <= len(digits) <= 15 else None
    if digits.startswith("00"):
        digits = digits[2:]
        return "+" + digits if 10 <= len(digits) <= 15 else None
    if digits.startswith("0") and len(digits) in (11, 12):
        digits = digits[1:]  # 0 + DDD + número
    if len(digits) in (10, 11):
        return "+55" + digits
    if 12 <= len(digits) <= 15:
        return "+" + digits
    return None


def ask_phone() -> str:
    """Pede o telefone no login e recusa token de bot (erro comum: colar o token aqui)."""
    while True:
        value = input("Digite o SEU telefone com DDI e DDD (ex.: +5521999999999; "
                      "sem o +DDI, assume Brasil +55): ").strip()
        if looks_like_bot_token(value):
            print(BOT_TOKEN_AS_PHONE_MSG)
            continue
        phone = normalize_phone(value)
        if phone:
            return phone
        print(INVALID_PHONE_MSG)


def check_notify_config() -> str:
    """Avisa no log se o backend de notificação não está configurado. Retorna o backend."""
    backend = notifier.backend()
    if backend == "telegram" and not (config.TELEGRAM_BOT_TOKEN or "").strip():
        log.warning("TELEGRAM_BOT_TOKEN não configurado no .env: os alertas de preço NÃO "
                    "poderão ser enviados (crie um bot no @BotFather — veja .env.example).")
    elif backend in ("callmebot", "twilio") and not (config.WHATSAPP_PHONE or "").strip():
        log.warning("WHATSAPP_PHONE não configurado no .env: os alertas de preço NÃO "
                    "poderão ser enviados por WhatsApp (veja .env.example).")
    return backend


async def run_client(client: TelegramClient, me, *,
                     on_new_offers: NewOffersCallback | None = None,
                     backfill_progress: ProgressCallback | None = None,
                     on_backfill_done: Callable[[], None] | None = None) -> None:
    """Roda o bot com um cliente já conectado e autorizado (conta de usuário `me`) até
    desconectar: handlers ao vivo, Mensagens Salvas, backfill e heartbeat.
    Compartilhado entre o modo console (run) e o service.BotService."""
    BackfillState.done = False
    backend = check_notify_config()
    log.info("Conectado como %s. Monitorando grupos e canais...", get_display_name(me))
    notifier.set_default_chat_id(me.id)
    if backend == "telegram":
        await ensure_notify_bot_started(client)
    register_handlers(client, on_new_offers=on_new_offers)

    async def backfill() -> None:
        try:
            await run_backfill(client, progress=backfill_progress, on_new_offers=on_new_offers)
        finally:
            _safe_call(on_backfill_done)

    tasks = [asyncio.create_task(backfill()), asyncio.create_task(heartbeat())]
    try:
        await client.run_until_disconnected()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run() -> None:
    if not config.is_telegram_configured():
        raise SystemExit(NOT_CONFIGURED_MSG)
    db.get_conn()
    client = make_client()
    await client.start(phone=ask_phone)
    me = await client.get_me()
    if getattr(me, "bot", False):
        await client.log_out()  # apaga a sessão de bot, para o próximo login ser com o telefone
        raise SystemExit(BOT_SESSION_MSG)
    await run_client(client, me)


def main() -> None:
    setup_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Encerrado pelo usuário.")


if __name__ == "__main__":
    main()
