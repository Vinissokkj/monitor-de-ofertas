import asyncio
from unittest.mock import MagicMock

import pytest
import requests

from monitor import config, notifier


@pytest.fixture(autouse=True)
def no_gap(monkeypatch):
    monkeypatch.setattr(notifier, "MIN_GAP_SECONDS", 0)
    monkeypatch.setattr(config, "WHATSAPP_PHONE", "+55 (21) 98888-7777")


def resp(status=200, text="Message queued. You will receive it in a few seconds."):
    r = MagicMock()
    r.status_code = status
    r.text = text
    return r


def test_phone_e164():
    assert notifier.phone_e164("+55 (21) 98888-7777") == "+5521988887777"
    assert notifier.phone_e164("5521988887777") == "+5521988887777"
    assert notifier.phone_e164("") == ""


def test_callmebot_ok(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "123456")
    get = MagicMock(return_value=resp())
    monkeypatch.setattr(notifier.requests, "get", get)

    assert asyncio.run(notifier.send_notification("Olá & ação")) is True
    args, kwargs = get.call_args
    assert args[0] == "https://api.callmebot.com/whatsapp.php"
    assert kwargs["params"] == {"phone": "+5521988887777", "text": "Olá & ação", "apikey": "123456"}
    assert kwargs["timeout"] > 0


def test_callmebot_url_encoding(monkeypatch):
    """Garante que o requests codifica '+', '&' e acentos na URL final."""
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "123456")
    seen = {}

    def fake_get(url, params, timeout):
        seen["url"] = requests.Request("GET", url, params=params).prepare().url
        return resp()
    monkeypatch.setattr(notifier.requests, "get", fake_get)
    asyncio.run(notifier.send_notification("a & b ç"))
    assert "phone=%2B5521988887777" in seen["url"]
    assert "text=a+%26+b+%C3%A7" in seen["url"]


def test_callmebot_truncates(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "k")
    get = MagicMock(return_value=resp())
    monkeypatch.setattr(notifier.requests, "get", get)
    asyncio.run(notifier.send_notification("palavra " * 500))
    assert len(get.call_args.kwargs["params"]["text"]) <= notifier.MAX_LEN_CALLMEBOT


def test_callmebot_missing_key(monkeypatch, caplog):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "")
    get = MagicMock()
    monkeypatch.setattr(notifier.requests, "get", get)
    assert asyncio.run(notifier.send_notification("x")) is False
    get.assert_not_called()
    assert "CALLMEBOT_APIKEY" in caplog.text


def test_callmebot_error_body(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "k")
    monkeypatch.setattr(notifier.requests, "get",
                        MagicMock(return_value=resp(200, "APIKey is invalid")))
    assert asyncio.run(notifier.send_notification("x")) is False


def test_callmebot_network_error(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "k")
    monkeypatch.setattr(notifier.requests, "get",
                        MagicMock(side_effect=requests.ConnectionError("sem rede")))
    assert asyncio.run(notifier.send_notification("x")) is False


def test_twilio_ok(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "twilio")
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setattr(config, "TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")
    post = MagicMock(return_value=resp(201, "{}"))
    monkeypatch.setattr(notifier.requests, "post", post)

    assert asyncio.run(notifier.send_notification("oi")) is True
    args, kwargs = post.call_args
    assert args[0] == "https://api.twilio.com/2010-04-01/Accounts/AC123/Messages.json"
    assert kwargs["auth"] == ("AC123", "tok")
    assert kwargs["data"] == {"From": "whatsapp:+14155238886",
                              "To": "whatsapp:+5521988887777", "Body": "oi"}


def test_twilio_from_without_prefix(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "twilio")
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setattr(config, "TWILIO_WHATSAPP_FROM", "+14155238886")
    post = MagicMock(return_value=resp(201, "{}"))
    monkeypatch.setattr(notifier.requests, "post", post)
    asyncio.run(notifier.send_notification("oi"))
    assert post.call_args.kwargs["data"]["From"] == "whatsapp:+14155238886"


def test_twilio_missing_config(monkeypatch, caplog):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "twilio")
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "")
    post = MagicMock()
    monkeypatch.setattr(notifier.requests, "post", post)
    assert asyncio.run(notifier.send_notification("oi")) is False
    post.assert_not_called()
    assert "TWILIO_ACCOUNT_SID" in caplog.text


def test_twilio_http_error(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "twilio")
    monkeypatch.setattr(config, "TWILIO_ACCOUNT_SID", "AC123")
    monkeypatch.setattr(config, "TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setattr(notifier.requests, "post", MagicMock(return_value=resp(401, "auth")))
    assert asyncio.run(notifier.send_notification("oi")) is False


def test_invalid_backend(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegrafo")
    assert asyncio.run(notifier.send_notification("oi")) is False


def test_rate_limit_gap(monkeypatch):
    monkeypatch.setattr(notifier, "MIN_GAP_SECONDS", 0.3)
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "k")
    monkeypatch.setattr(notifier.requests, "get", MagicMock(return_value=resp()))
    import time

    async def two():
        t0 = time.monotonic()
        await asyncio.gather(notifier.send_notification("a"), notifier.send_notification("b"))
        return time.monotonic() - t0
    assert asyncio.run(two()) >= 0.25


def test_network_error_log_is_sanitized(monkeypatch, caplog):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "callmebot")
    monkeypatch.setattr(config, "CALLMEBOT_APIKEY", "987654")
    url = ("https://api.callmebot.com/whatsapp.php?phone=%2B5521988887777"
           "&text=oi&apikey=987654")
    monkeypatch.setattr(notifier.requests, "get",
                        MagicMock(side_effect=requests.ConnectionError(f"Max retries: {url}")))
    assert asyncio.run(notifier.send_notification("x")) is False
    assert "ConnectionError" in caplog.text
    assert "987654" not in caplog.text and "apikey=" not in caplog.text.replace("apikey=***", "")
    assert "5521988887777" not in caplog.text


# ------------------------------------------------------------ backend telegram
def tg_resp(ok=True, status=200, description=""):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = {"ok": ok, "result": {"message_id": 1}, "description": description}
    r.text = description
    return r


def test_telegram_ok_uses_default_chat(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegram")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:ABCsecret")
    monkeypatch.setattr(config, "TELEGRAM_NOTIFY_CHAT_ID", "")
    notifier.set_default_chat_id(42)
    post = MagicMock(return_value=tg_resp())
    monkeypatch.setattr(notifier.requests, "post", post)

    assert asyncio.run(notifier.send_notification("oferta")) is True
    args, kwargs = post.call_args
    assert args[0] == "https://api.telegram.org/bot123:ABCsecret/sendMessage"
    assert kwargs["json"]["chat_id"] == 42 and kwargs["json"]["text"] == "oferta"


def test_telegram_explicit_chat_id_and_truncate(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegram")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setattr(config, "TELEGRAM_NOTIFY_CHAT_ID", "999")
    post = MagicMock(return_value=tg_resp())
    monkeypatch.setattr(notifier.requests, "post", post)
    asyncio.run(notifier.send_notification("palavra " * 1000))
    payload = post.call_args.kwargs["json"]
    assert payload["chat_id"] == "999" and len(payload["text"]) <= notifier.MAX_LEN_TELEGRAM


def test_telegram_missing_token(monkeypatch, caplog):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegram")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    notifier.set_default_chat_id(42)
    assert asyncio.run(notifier.send_notification("x")) is False
    assert "TELEGRAM_BOT_TOKEN" in caplog.text


def test_telegram_api_error_and_token_not_logged(monkeypatch, caplog):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegram")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:SUPERSECRET")
    notifier.set_default_chat_id(42)
    monkeypatch.setattr(notifier.requests, "post",
                        MagicMock(return_value=tg_resp(False, 400, "Bad Request: chat not found")))
    assert asyncio.run(notifier.send_notification("x")) is False
    assert "INICIAR" in caplog.text

    def boom(*a, **k):
        raise requests.ConnectionError("failed https://api.telegram.org/bot123:SUPERSECRET/x")
    monkeypatch.setattr(notifier.requests, "post", boom)
    assert asyncio.run(notifier.send_notification("x")) is False
    assert "SUPERSECRET" not in caplog.text


def test_default_backend_is_telegram(monkeypatch):
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "")
    assert notifier.backend() == "telegram"
    assert notifier.max_len() == notifier.MAX_LEN_TELEGRAM
