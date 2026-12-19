"""Envio das notificações de alerta.

Backends (config.NOTIFY_BACKEND):
  * telegram  (padrão) — um bot do @BotFather manda a mensagem para você (com notificação).
  * callmebot — WhatsApp grátis para o seu próprio número (config.WHATSAPP_PHONE).
  * twilio    — WhatsApp via Twilio.

`send_notification` nunca levanta exceção: retorna True/False e registra falhas no log.
`send_whatsapp` é um apelido mantido por compatibilidade.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import requests

import config

log = logging.getLogger(__name__)

CALLMEBOT_URL = "https://api.callmebot.com/whatsapp.php"
TWILIO_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"

HTTP_TIMEOUT = 20          # segundos
MAX_LEN_CALLMEBOT = 1000   # CallMeBot recusa/corta textos longos (vai na URL via GET)
MAX_LEN_TWILIO = 1600      # limite do corpo de mensagem no Twilio
MAX_LEN_TELEGRAM = 4000    # limite do Telegram é 4096
MIN_GAP_SECONDS = 5.0      # intervalo mínimo entre envios (CallMeBot limita a taxa)
MIN_GAP_TELEGRAM = 1.0     # Bot API: ~1 msg/s por chat

# chat_id padrão para o backend telegram (o próprio usuário; definido pelo main.py)
_default_chat_id: int | str | None = None


def set_default_chat_id(chat_id: int | str | None) -> None:
    global _default_chat_id
    _default_chat_id = chat_id


def backend() -> str:
    return (config.NOTIFY_BACKEND or "telegram").strip().lower()


def max_len() -> int:
    return {"callmebot": MAX_LEN_CALLMEBOT, "twilio": MAX_LEN_TWILIO}.get(backend(),
                                                                           MAX_LEN_TELEGRAM)


def _min_gap() -> float:
    return MIN_GAP_SECONDS if backend() == "callmebot" else min(MIN_GAP_SECONDS, MIN_GAP_TELEGRAM)

_send_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None
_last_send = 0.0


def _get_lock() -> asyncio.Lock:
    """Lock por event loop (evita erro se o loop mudar, ex.: testes com asyncio.run)."""
    global _send_lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _send_lock is None or _lock_loop is not loop:
        _send_lock = asyncio.Lock()
        _lock_loop = loop
    return _send_lock


_QUERY_RE = re.compile(r"\?[^\s'\"<>)]*")
_SECRET_PARAM_RE = re.compile(r"(apikey|phone|token|auth_token)=[^&\s'\"<>)]*", re.I)


def _sanitize(text: object, limit: int = 300) -> str:
    """Remove query strings e segredos (apikey, token Twilio, telefone) de mensagens de log."""
    s = str(text or "")
    secrets = [config.CALLMEBOT_APIKEY, config.TWILIO_AUTH_TOKEN, config.TELEGRAM_BOT_TOKEN,
               phone_e164(config.WHATSAPP_PHONE), (config.WHATSAPP_PHONE or "").strip()]
    for secret in secrets:
        secret = (secret or "").strip()
        if len(secret) >= 4:
            s = s.replace(secret, "***")
            if secret.startswith("+"):
                s = s.replace("%2B" + secret[1:], "***")
    s = _SECRET_PARAM_RE.sub(lambda m: m.group(1) + "=***", s)
    s = _QUERY_RE.sub("?***", s)
    return s[:limit]


def _exc_info(e: BaseException) -> str:
    """'Tipo: mensagem sanitizada' (nunca a URL completa com apikey/phone)."""
    return f"{type(e).__name__}: {_sanitize(e)}"


def phone_e164(phone: str | None) -> str:
    """'+55 (21) 99999-9999' -> '+5521999999999'. Sem '+', assume já com DDI."""
    digits = re.sub(r"\D", "", phone or "")
    return "+" + digits if digits else ""


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    suffix = "\n…(cortado)"
    cut = text[: limit - len(suffix)]
    # tenta cortar numa quebra de linha/espaço para não partir palavras
    pos = max(cut.rfind("\n"), cut.rfind(" "))
    if pos > limit * 0.6:
        cut = cut[:pos]
    return cut.rstrip() + suffix


def _send_callmebot(text: str) -> bool:
    apikey = (config.CALLMEBOT_APIKEY or "").strip()
    phone = phone_e164(config.WHATSAPP_PHONE)
    if not apikey:
        log.error("WhatsApp (CallMeBot): CALLMEBOT_APIKEY não configurada no .env — "
                  "veja .env.example para obter a chave.")
        return False
    if not phone:
        log.error("WhatsApp (CallMeBot): WHATSAPP_PHONE não configurado.")
        return False
    params = {"phone": phone, "text": truncate(text, MAX_LEN_CALLMEBOT), "apikey": apikey}
    try:
        resp = requests.get(CALLMEBOT_URL, params=params, timeout=HTTP_TIMEOUT)
    except requests.RequestException as e:
        log.error("WhatsApp (CallMeBot): erro de rede: %s", _exc_info(e))
        return False
    body = (resp.text or "")[:300]
    # CallMeBot costuma responder 200 mesmo com erro; o corpo indica o resultado.
    low = body.lower()
    if resp.status_code != 200 or "error" in low or "apikey is invalid" in low:
        log.error("WhatsApp (CallMeBot): falha HTTP %s: %s", resp.status_code, _sanitize(body))
        return False
    return True


def _send_twilio(text: str) -> bool:
    sid = (config.TWILIO_ACCOUNT_SID or "").strip()
    token = (config.TWILIO_AUTH_TOKEN or "").strip()
    sender = (config.TWILIO_WHATSAPP_FROM or "").strip()
    phone = phone_e164(config.WHATSAPP_PHONE)
    missing = [n for n, v in (("TWILIO_ACCOUNT_SID", sid), ("TWILIO_AUTH_TOKEN", token),
                              ("TWILIO_WHATSAPP_FROM", sender), ("WHATSAPP_PHONE", phone)) if not v]
    if missing:
        log.error("WhatsApp (Twilio): configuração ausente no .env: %s", ", ".join(missing))
        return False
    if not sender.startswith("whatsapp:"):
        sender = "whatsapp:" + phone_e164(sender)
    data = {"From": sender, "To": "whatsapp:" + phone, "Body": truncate(text, MAX_LEN_TWILIO)}
    try:
        resp = requests.post(TWILIO_URL.format(sid=sid), data=data, auth=(sid, token),
                             timeout=HTTP_TIMEOUT)
    except requests.RequestException as e:
        log.error("WhatsApp (Twilio): erro de rede: %s", _exc_info(e))
        return False
    if resp.status_code not in (200, 201):
        log.error("WhatsApp (Twilio): falha HTTP %s: %s", resp.status_code,
                  _sanitize(resp.text or ""))
        return False
    return True


def telegram_call(method: str, payload: dict | None = None) -> dict | None:
    """Chama a Bot API do Telegram. Retorna o campo 'result' ou None (erro já logado)."""
    token = (config.TELEGRAM_BOT_TOKEN or "").strip()
    if not token:
        log.error("Telegram: TELEGRAM_BOT_TOKEN não configurado no .env (crie um bot no "
                  "@BotFather — veja .env.example).")
        return None
    try:
        resp = requests.post(TELEGRAM_API.format(token=token, method=method),
                             json=payload or {}, timeout=HTTP_TIMEOUT)
    except requests.RequestException as e:
        log.error("Telegram (%s): erro de rede: %s", method, _exc_info(e))
        return None
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or not data.get("ok"):
        desc = data.get("description") or resp.text or ""
        log.error("Telegram (%s): falha HTTP %s: %s", method, resp.status_code, _sanitize(desc))
        if "chat not found" in desc.lower() or "bot can't initiate" in desc.lower():
            log.error("Telegram: abra o seu bot no Telegram e toque em INICIAR (/start) "
                      "para ele poder te mandar mensagens.")
        return None
    return data.get("result")


def _send_telegram(text: str) -> bool:
    chat_id = (config.TELEGRAM_NOTIFY_CHAT_ID or "").strip() or _default_chat_id
    if not chat_id:
        log.error("Telegram: destinatário desconhecido (TELEGRAM_NOTIFY_CHAT_ID vazio e o "
                  "bot principal ainda não conectou).")
        return False
    result = telegram_call("sendMessage", {"chat_id": chat_id,
                                           "text": truncate(text, MAX_LEN_TELEGRAM)})
    return result is not None


def _send_sync(text: str) -> bool:
    b = backend()
    if b == "telegram":
        return _send_telegram(text)
    if b == "twilio":
        return _send_twilio(text)
    if b == "callmebot":
        return _send_callmebot(text)
    log.error("NOTIFY_BACKEND inválido: %r (use 'telegram', 'callmebot' ou 'twilio')", b)
    return False


async def send_notification(text: str) -> bool:
    """Envia `text` pelo backend configurado. Nunca levanta exceção."""
    global _last_send
    try:
        async with _get_lock():
            wait = _min_gap() - (time.monotonic() - _last_send)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                ok = await asyncio.to_thread(_send_sync, text)
            finally:
                _last_send = time.monotonic()
        if ok:
            log.info("Notificação enviada via %s (%d caracteres).", backend(), len(text))
        return ok
    except Exception as e:  # noqa: BLE001 - nunca propagar
        # Sem traceback: poderia conter a URL completa com apikey/token/phone.
        log.error("Notificação: erro inesperado ao enviar: %s", _exc_info(e))
        return False


send_whatsapp = send_notification  # compatibilidade
