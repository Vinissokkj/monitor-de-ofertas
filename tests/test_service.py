"""BotService sem rede: TelegramClient substituído por um cliente falso assíncrono."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from telethon.errors import PhoneCodeInvalidError, SessionPasswordNeededError
from telethon.tl.types import User

import config
import db
import main
import notifier
import service


class FakeClient:
    instances: list["FakeClient"] = []
    authorized = False
    needs_password = False
    invalid_codes = 0
    is_bot = False
    dialogs: list = []
    connect_failures = 0          # quantas próximas conexões falham com ConnectionError
    connect_error: Exception | None = None   # erro (não-rede) levantado no connect
    get_me_error: Exception | None = None
    send_code_errors: list = []   # exceções levantadas nos próximos send_code_request
    sign_in_error: Exception | None = None
    disconnect_delay = 0.0

    def __init__(self, session, api_id, api_hash, **kwargs):
        self.loop = asyncio.get_running_loop()  # criado dentro do loop do serviço
        self.thread = threading.current_thread()
        self.session = session
        self.kwargs = kwargs
        self.calls: list = []
        self._disconnected = asyncio.Event()
        self._authorized = type(self).authorized
        self._bad_codes = type(self).invalid_codes
        FakeClient.instances.append(self)

    async def connect(self):
        self.calls.append(("connect",))
        if FakeClient.connect_failures > 0:
            FakeClient.connect_failures -= 1
            raise ConnectionError("sem rede")
        if self.connect_error is not None:
            raise self.connect_error

    def drop(self):
        """Simula queda de conexão (chamado de outra thread)."""
        self.loop.call_soon_threadsafe(self._disconnected.set)

    async def is_user_authorized(self):
        return self._authorized

    async def send_code_request(self, phone):
        self.calls.append(("send_code_request", phone))
        if self.send_code_errors:
            raise self.send_code_errors.pop(0)

    async def sign_in(self, phone=None, code=None, *, password=None):
        self.calls.append(("sign_in", phone, code, password))
        if self.sign_in_error is not None:
            raise self.sign_in_error
        if password is not None:
            self._authorized = True
            return
        if self._bad_codes:
            self._bad_codes -= 1
            raise PhoneCodeInvalidError(request=None)
        if self.needs_password:
            raise SessionPasswordNeededError(request=None)
        self._authorized = True

    async def get_me(self):
        if self.get_me_error is not None:
            raise self.get_me_error
        return User(id=42, first_name="Fulano", last_name="Tal", bot=self.is_bot)

    async def log_out(self):
        self.calls.append(("log_out",))
        self._disconnected.set()

    def on(self, _event):
        return lambda f: f

    async def iter_dialogs(self):
        for d in self.dialogs:
            yield d

    async def send_message(self, *a, **k):
        self.calls.append(("send_message", a))

    async def run_until_disconnected(self):
        await self._disconnected.wait()

    async def disconnect(self):
        self.calls.append(("disconnect",))
        self._disconnected.set()
        if self.disconnect_delay:
            await asyncio.sleep(self.disconnect_delay)
        self.calls.append(("disconnect_done",))


# Timeouts generosos: só são atingidos se algo travar de verdade; em máquina carregada
# (build, antivírus, outra suíte em paralelo) a thread do serviço pode demorar bem mais.
TIMEOUT = 30.0


def wait_until(cond, timeout=TIMEOUT, msg=""):
    """Espera (polling) até cond() ser verdadeiro; falha com msg se estourar o tempo."""
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() >= deadline:
            raise AssertionError(f"condição não satisfeita em {timeout}s: {msg() if callable(msg) else msg}")
        time.sleep(0.01)


def join(svc, timeout=TIMEOUT):
    svc._thread.join(timeout)
    assert not svc._thread.is_alive(), "thread do serviço não terminou"


class Recorder:
    def __init__(self):
        self.states: list[tuple[str, str]] = []
        self.logs: list[str] = []
        self.new_offers: list[int] = []
        self.cond = threading.Condition()

    def on_state(self, state, detail):
        with self.cond:
            self.states.append((state, detail))
            self.cond.notify_all()

    def wait_for(self, state, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        with self.cond:
            while not any(s == state for s, _ in self.states):
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError(f"estado {state!r} não chegou: {self.states}")
                self.cond.wait(left)

    def names(self):
        return [s for s, _ in self.states]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "TELEGRAM_API_ID", 123)
    monkeypatch.setattr(config, "TELEGRAM_API_HASH", "hash")
    monkeypatch.setattr(config, "TELEGRAM_SESSION", str(tmp_path / "sess"))
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(config, "NOTIFY_BACKEND", "telegram")
    monkeypatch.setattr(service, "TelegramClient", FakeClient)
    monkeypatch.setattr(FakeClient, "instances", [])
    monkeypatch.setattr(FakeClient, "dialogs", [])
    monkeypatch.setattr(FakeClient, "connect_failures", 0)
    monkeypatch.setattr(FakeClient, "send_code_errors", [])
    db._conn = None
    main.BackfillState.done = False
    notifier.set_default_chat_id(None)
    # Rastreia todo BotService criado no teste para pará-lo no teardown: uma thread de
    # serviço que sobrevive ao teste (ex.: assert falhou antes de svc.stop()) continuaria
    # usando db._conn/config/notifier/handlers de log globais do teste SEGUINTE.
    created: list[service.BotService] = []
    real_init = service.BotService.__init__

    def tracking_init(self, *a, **k):
        real_init(self, *a, **k)
        created.append(self)
    monkeypatch.setattr(service.BotService, "__init__", tracking_init)
    yield
    for svc in created:
        svc.stop()
        if svc._thread is not None:
            svc._thread.join(TIMEOUT)
        svc.close()
    import logging
    for name in service.FORWARDED_LOGGERS:
        lg = logging.getLogger(name)
        for h in list(lg.handlers):
            if isinstance(h, service._CallbackLogHandler):
                lg.removeHandler(h)
    notifier.set_default_chat_id(None)
    main.BackfillState.done = False
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def make_service(rec: Recorder, **kw) -> service.BotService:
    return service.BotService(rec.on_state, on_log=rec.logs.append,
                              on_new_offers=rec.new_offers.append, **kw)


def asker(values, log, name):
    it = iter(values)

    def ask():
        log.append(name)
        return next(it)
    return ask


def test_login_with_code_and_password(monkeypatch):
    monkeypatch.setattr(FakeClient, "needs_password", True)
    monkeypatch.setattr(FakeClient, "invalid_codes", 1)
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker(["+55 (21) 99999-9999"], asked, "phone"),
              asker(["000", "1 2 3 4 5"], asked, "code"),
              asker([" s3nha "], asked, "password"))
    rec.wait_for("conectado")
    assert svc.state == "conectado"
    assert svc.account_name == "Fulano Tal"
    client = FakeClient.instances[0]
    assert client.thread.name == "BotService" and client.thread is not threading.main_thread()
    assert asked == ["phone", "code", "code", "password"]
    assert ("send_code_request", "+5521999999999") in client.calls
    assert ("sign_in", "+5521999999999", "12345", None) in client.calls
    assert ("sign_in", None, None, " s3nha ") in client.calls
    assert ("erro", "Código inválido. Confira o código recebido no Telegram.") in rec.states
    assert rec.names()[:2] == ["conectando", "aguardando_login"]
    # o log vem de main.run_client, emitido DEPOIS do estado "conectado": esperar por ele
    wait_until(lambda: any("Conectado como Fulano Tal" in line for line in rec.logs),
               msg=lambda: rec.logs)

    svc.stop()
    assert svc.state == "parado" and rec.states[-1] == ("parado", "")
    assert ("disconnect",) in client.calls
    svc.stop()  # idempotente
    assert rec.states[-1] == ("parado", "")
    assert svc.account_name is None


def test_cancel_phone_goes_to_stopped():
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker([None], asked, "phone"), asker([], asked, "code"),
              asker([], asked, "password"))
    join(svc)
    assert asked == ["phone"]
    assert rec.states[-1] == ("parado", "") and svc.state == "parado"
    assert ("disconnect",) in FakeClient.instances[0].calls


def test_cancel_code_goes_to_stopped():
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker(["+5521999999999"], asked, "phone"), asker([None], asked, "code"),
              asker([], asked, "password"))
    join(svc)
    assert asked == ["phone", "code"] and rec.states[-1] == ("parado", "")


def test_bot_token_as_phone_is_rejected():
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker(["123456:AAH-token", "+5521999999999"], asked, "phone"),
              asker([None], asked, "code"), asker([], asked, "password"))
    join(svc)
    assert asked == ["phone", "phone", "code"]
    assert ("erro", main.BOT_TOKEN_AS_PHONE_MSG) in rec.states
    calls = FakeClient.instances[0].calls
    assert [c for c in calls if c[0] == "send_code_request"] == [
        ("send_code_request", "+5521999999999")]


def test_bot_token_attempts_exhausted_is_error():
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker(["1:a", "2:b", "3:c"], asked, "phone"), asker([], asked, "code"),
              asker([], asked, "password"))
    join(svc)
    assert asked == ["phone"] * 3
    assert rec.states[-1][0] == "erro" and svc.state == "erro"


def test_bot_session_is_rejected(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    monkeypatch.setattr(FakeClient, "is_bot", True)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: pytest.fail("não deveria pedir telefone"), lambda: None, lambda: None)
    join(svc)
    assert ("log_out",) in FakeClient.instances[0].calls
    assert rec.states[-1] == ("erro", main.BOT_SESSION_MSG)


def test_not_configured(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_API_ID", 0)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    join(svc)
    assert rec.states == [("erro", main.NOT_CONFIGURED_MSG)]
    assert FakeClient.instances == []


def test_backfill_progress_new_offers_and_restart(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    dialogs = [SimpleNamespace(name=n, id=i, entity=n, is_group=True, is_channel=False)
               for i, n in enumerate(["A", "B"])]
    monkeypatch.setattr(FakeClient, "dialogs", dialogs)

    async def fake_dialog(client, d, cutoff):
        return 3 if d.name == "B" else 0
    monkeypatch.setattr(main, "backfill_dialog", fake_dialog)

    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("sincronizando")
    wait_until(lambda: rec.states[-1][0] == "conectado" and len(rec.names()) >= 5,
               msg=lambda: rec.states)
    assert rec.states == [("conectando", ""), ("conectado", "Fulano Tal"),
                          ("sincronizando", "grupo 1/2"), ("sincronizando", "grupo 2/2"),
                          ("conectado", "Fulano Tal")]
    assert rec.new_offers == [3]

    svc.stop()
    assert rec.states[-1] == ("parado", "")
    # reinicia depois de parar
    svc.start(lambda: None, lambda: None, lambda: None)
    wait_until(lambda: rec.states.count(("conectado", "Fulano Tal")) >= 3,
               msg=lambda: rec.states)
    assert len(FakeClient.instances) == 2
    svc.stop()
    assert rec.states[-1] == ("parado", "") and not svc._thread.is_alive()


def test_stop_while_waiting_for_login_does_not_hang():
    rec = Recorder()
    release = threading.Event()

    def slow_phone():
        release.wait(10)
        return None

    svc = make_service(rec)
    svc.start(slow_phone, lambda: None, lambda: None)
    rec.wait_for("aguardando_login")
    t0 = time.monotonic()
    svc.stop()
    assert time.monotonic() - t0 < service.STOP_TIMEOUT  # não esperou o join estourar
    assert not svc._thread.is_alive() and rec.states[-1] == ("parado", "")
    release.set()


def test_stop_without_start_is_noop():
    rec = Recorder()
    svc = make_service(rec)
    svc.stop()
    svc.stop()
    assert rec.states == [] and svc.state == "parado"


def test_callbacks_exceptions_are_swallowed(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)

    def bad_state(*_):
        raise RuntimeError("gui quebrou")

    def bad_log(_):
        raise RuntimeError("gui quebrou")

    svc = service.BotService(bad_state, on_log=bad_log)
    svc.start(lambda: None, lambda: None, lambda: None)
    wait_until(lambda: svc.state == "conectado", msg=lambda: svc.state)
    svc.stop()
    assert svc.state == "parado"


def test_send_test_notification_when_stopped(monkeypatch):
    sent = []

    async def fake_send(text):
        sent.append(text)
        return True
    monkeypatch.setattr(notifier, "send_notification", fake_send)
    svc = make_service(Recorder())
    assert svc.send_test_notification().result(TIMEOUT) is True
    assert sent and "Teste" in sent[0]


def test_send_test_notification_when_running(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    loops = []

    async def fake_send(text):
        loops.append(asyncio.get_running_loop())
        return False
    monkeypatch.setattr(notifier, "send_notification", fake_send)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("conectado")
    assert svc.send_test_notification().result(TIMEOUT) is False
    assert loops == [FakeClient.instances[0].loop]
    svc.stop()


# ---------------------------------------------------------------- reconexão (rede)
def fast_reconnect(monkeypatch, lo=0.05, hi=0.2):
    monkeypatch.setattr(service, "RECONNECT_MIN", lo)
    monkeypatch.setattr(service, "RECONNECT_MAX", hi)


def details(rec, state="conectando"):
    return [d for s, d in rec.states if s == state]


def test_client_created_with_reconnect_options(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("conectado")
    kw = FakeClient.instances[0].kwargs
    assert kw["connection_retries"] is None and kw["auto_reconnect"] is True
    assert kw["retry_delay"] == 5 and kw["request_retries"] >= 1
    assert kw == main.CLIENT_KWARGS
    svc.stop()


def test_reconnects_after_disconnect_reusing_session(monkeypatch):
    fast_reconnect(monkeypatch)
    monkeypatch.setattr(FakeClient, "authorized", True)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: pytest.fail("não deveria pedir telefone"), lambda: None, lambda: None)
    rec.wait_for("conectado")
    FakeClient.instances[0].drop()  # queda de conexão (não foi stop)
    wait_until(lambda: rec.states.count(("conectado", "Fulano Tal")) >= 2,
               msg=lambda: rec.states)
    assert len(FakeClient.instances) == 2
    a, b = FakeClient.instances
    assert a.session == b.session  # mesma sessão: sem novo login
    assert ("disconnect",) in a.calls
    assert "Reconectando em 0.05s..." in details(rec)
    assert "erro" not in rec.names()
    svc.stop()
    assert rec.states[-1] == ("parado", "")


def test_connect_network_errors_retry_with_exponential_backoff(monkeypatch):
    fast_reconnect(monkeypatch, 0.01, 0.02)
    monkeypatch.setattr(FakeClient, "authorized", True)
    monkeypatch.setattr(FakeClient, "connect_failures", 3)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("conectado")
    waits = [d for d in details(rec) if d.startswith("Reconectando em")]
    assert waits == ["Reconectando em 0.01s...", "Reconectando em 0.02s...",
                     "Reconectando em 0.02s..."]  # dobra e para no teto
    assert len(FakeClient.instances) == 4
    assert "erro" not in rec.names()
    svc.stop()


def test_stop_interrupts_reconnect_wait(monkeypatch):
    fast_reconnect(monkeypatch, 60, 120)
    monkeypatch.setattr(FakeClient, "connect_failures", 100)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    wait_until(lambda: "Reconectando em 60s..." in details(rec), msg=lambda: rec.states)
    t0 = time.monotonic()
    svc.stop()
    assert time.monotonic() - t0 < 5
    assert not svc._thread.is_alive() and rec.states[-1] == ("parado", "")
    assert len(FakeClient.instances) == 1


def test_non_network_connect_error_is_not_retried(monkeypatch):
    fast_reconnect(monkeypatch)
    monkeypatch.setattr(FakeClient, "connect_error", ValueError("config ruim"))
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    join(svc)
    assert rec.states[-1] == ("erro", "Não foi possível conectar ao Telegram: config ruim")
    assert len(FakeClient.instances) == 1


def test_auth_error_is_not_retried(monkeypatch):
    from telethon.errors import AuthKeyUnregisteredError
    fast_reconnect(monkeypatch)
    monkeypatch.setattr(FakeClient, "authorized", True)
    monkeypatch.setattr(FakeClient, "get_me_error", AuthKeyUnregisteredError(request=None))
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    join(svc)
    assert rec.states[-1][0] == "erro"
    assert len(FakeClient.instances) == 1


def test_is_network_error():
    import socket
    assert service.is_network_error(ConnectionResetError())
    assert service.is_network_error(TimeoutError())
    assert service.is_network_error(socket.gaierror())
    assert service.is_network_error(OSError(10051, "rede inacessível"))
    assert not service.is_network_error(PermissionError())
    assert not service.is_network_error(ValueError())


# ---------------------------------------------------------------- stop()
def test_second_stop_does_not_interrupt_disconnect(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    monkeypatch.setattr(FakeClient, "disconnect_delay", 0.5)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("conectado")
    client = FakeClient.instances[0]
    first = threading.Thread(target=svc.stop)
    first.start()
    wait_until(lambda: ("disconnect",) in client.calls, msg=lambda: client.calls)
    svc.stop()  # segundo stop durante o disconnect
    first.join(TIMEOUT)
    assert ("disconnect_done",) in client.calls
    assert rec.states[-1] == ("parado", "")


def test_stop_calls_on_state_without_holding_lock():
    locked = []
    box = []

    def on_state(state, detail):
        locked.append((state, box[0]._lock.locked()))

    svc = service.BotService(on_state)
    box.append(svc)
    svc._state = "erro"  # ex.: o serviço terminou com erro
    svc.stop()
    assert locked == [("parado", False)]


# ---------------------------------------------------------------- login: erros do Telegram
def run_login(phones=("+5521999999999",), codes=("12345",)):
    rec, asked = Recorder(), []
    svc = make_service(rec)
    svc.start(asker(list(phones) + [None], asked, "phone"),
              asker(list(codes) + [None], asked, "code"), asker([None], asked, "password"))
    join(svc)
    return rec, asked


def test_login_flood_wait_message(monkeypatch):
    from telethon.errors import FloodWaitError
    monkeypatch.setattr(FakeClient, "send_code_errors",
                        [FloodWaitError(request=None, capture=301)])
    rec, _ = run_login()
    assert rec.states[-1] == ("erro", "Muitas tentativas. Aguarde 6 minutos e tente de novo.")


def test_login_flood_wait_on_sign_in(monkeypatch):
    from telethon.errors import FloodWaitError
    monkeypatch.setattr(FakeClient, "sign_in_error", FloodWaitError(request=None, capture=30))
    rec, _ = run_login()
    assert rec.states[-1] == ("erro", "Muitas tentativas. Aguarde 1 minuto e tente de novo.")


def test_login_api_id_invalid(monkeypatch):
    from telethon.errors import ApiIdInvalidError
    monkeypatch.setattr(FakeClient, "send_code_errors", [ApiIdInvalidError(request=None)])
    rec, _ = run_login()
    assert rec.states[-1] == ("erro", service.API_ID_INVALID_MSG)


def test_login_phone_banned(monkeypatch):
    from telethon.errors import PhoneNumberBannedError
    monkeypatch.setattr(FakeClient, "send_code_errors", [PhoneNumberBannedError(request=None)])
    rec, _ = run_login()
    assert rec.states[-1] == ("erro", service.PHONE_BANNED_MSG)


def test_login_phone_invalid_asks_again(monkeypatch):
    from telethon.errors import PhoneNumberInvalidError
    monkeypatch.setattr(FakeClient, "send_code_errors", [PhoneNumberInvalidError(request=None)])
    rec, asked = run_login(phones=("+5521911111111", "21999999999"), codes=())
    assert asked == ["phone", "phone", "code"]
    assert ("erro", main.INVALID_PHONE_MSG) in rec.states
    sends = [c for c in FakeClient.instances[0].calls if c[0] == "send_code_request"]
    assert sends == [("send_code_request", "+5521911111111"),
                     ("send_code_request", "+5521999999999")]  # sem DDI: assume +55
    assert rec.states[-1] == ("parado", "")  # código cancelado


# ---------------------------------------------------------------- close() / notificação
def test_close_removes_log_handlers():
    import logging
    svc = make_service(Recorder())
    handler = svc._log_handler
    assert all(handler in logging.getLogger(n).handlers for n in service.FORWARDED_LOGGERS)
    svc.close()
    assert not any(handler in logging.getLogger(n).handlers for n in service.FORWARDED_LOGGERS)
    svc.close()  # idempotente


def test_pending_test_notification_finishes_when_service_stops(monkeypatch):
    monkeypatch.setattr(FakeClient, "authorized", True)
    started = threading.Event()

    async def never(text):
        started.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(notifier, "send_notification", never)
    rec = Recorder()
    svc = make_service(rec)
    svc.start(lambda: None, lambda: None, lambda: None)
    rec.wait_for("conectado")
    fut = svc.send_test_notification()
    assert started.wait(TIMEOUT)
    svc.stop()
    wait_until(fut.done, msg="future da notificação de teste não terminou")
    assert fut.cancelled()
