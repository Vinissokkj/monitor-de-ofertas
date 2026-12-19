"""Monitor do Telegram rodando em segundo plano (thread própria com event loop asyncio).

Usado pela interface gráfica (app.py). Reaproveita a lógica do modo console (main.py):
`main.run_client` faz tudo depois do login (handlers, Mensagens Salvas, backfill,
heartbeat, bot de notificações).

Estados (`on_state(estado, detalhe)`): "parado", "conectando", "aguardando_login",
"conectado" (detalhe = nome da conta), "sincronizando" (detalhe = "grupo i/N"),
"erro" (detalhe = mensagem legível). Se a conexão cair (rede), o serviço volta para
"conectando" (detalhe = "Reconectando em Ns...") e tenta de novo com espera exponencial
(RECONNECT_MIN..RECONNECT_MAX), reaproveitando a sessão. Todos os callbacks são chamados de threads do
serviço (nunca da thread da GUI) e exceções neles são ignoradas (registradas no log).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

from telethon import TelegramClient
from telethon.errors import (ApiIdInvalidError, FloodWaitError, PasswordHashInvalidError,
                             PhoneCodeExpiredError, PhoneCodeInvalidError,
                             PhoneNumberBannedError, PhoneNumberInvalidError,
                             SessionPasswordNeededError)
from telethon.utils import get_display_name

import config
import db
import main
import notifier

log = logging.getLogger("service")

FORWARDED_LOGGERS = ("bot", "alerts", "notifier", "service")
MAX_ATTEMPTS = 3
STOP_TIMEOUT = 10.0
DISCONNECT_TIMEOUT = 5.0
RECONNECT_MIN = 5.0    # s: primeira espera antes de reconectar
RECONNECT_MAX = 120.0  # s: teto da espera exponencial
TEST_MESSAGE = ("✅ Teste do bot de ofertas: se você recebeu esta mensagem, "
                "os alertas estão funcionando!")

STATE_STOPPED = "parado"
STATE_CONNECTING = "conectando"
STATE_LOGIN = "aguardando_login"
STATE_CONNECTED = "conectado"
STATE_SYNCING = "sincronizando"
STATE_ERROR = "erro"

API_ID_INVALID_MSG = "API ID/API Hash inválidos — confira em Configurações (my.telegram.org)."
PHONE_BANNED_MSG = ("Este número de telefone foi banido pelo Telegram e não pode entrar. "
                    "Use outra conta ou fale com o suporte do Telegram.")

# OSError "de arquivo" não é queda de rede: não adianta reconectar.
_NON_NETWORK_OS_ERRORS = (PermissionError, FileNotFoundError, FileExistsError,
                          IsADirectoryError, NotADirectoryError)


def is_network_error(exc: BaseException) -> bool:
    """True para falhas de rede/conexão (ConnectionError, TimeoutError, socket...)."""
    return isinstance(exc, OSError) and not isinstance(exc, _NON_NETWORK_OS_ERRORS)


def flood_wait_msg(seconds: int | None) -> str:
    minutes = max(1, math.ceil((seconds or 0) / 60))
    unit = "minuto" if minutes == 1 else "minutos"
    return f"Muitas tentativas. Aguarde {minutes} {unit} e tente de novo."


def _fmt_seconds(value: float) -> str:
    return f"{value:g}"


def _ensure_valid_telethon_session(session_path: str | Path) -> None:
    """Remove arquivo .session corrompido/incompleto antes de abrir no Telethon."""
    raw = str(session_path or "")
    if not raw or raw == ":memory:":
        return
    p = Path(raw)
    if p.suffix != ".session":
        p = p.with_name(p.name + ".session")
    if not p.is_file():
        return
    broken = False
    try:
        conn = sqlite3.connect(str(p))
        try:
            has_version = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='version'"
            ).fetchone()
            if has_version:
                ver_row = conn.execute("SELECT version FROM version LIMIT 1").fetchone()
                if ver_row is None:
                    has_sessions = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'"
                    ).fetchone()
                    sess_ok = False
                    if has_sessions:
                        sess_row = conn.execute(
                            "SELECT auth_key FROM sessions "
                            "WHERE auth_key IS NOT NULL AND length(auth_key) > 0 LIMIT 1"
                        ).fetchone()
                        sess_ok = sess_row is not None
                    if not sess_ok:
                        broken = True
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        broken = True
    except Exception:  # noqa: BLE001
        return
    if not broken:
        return
    log.warning("Sessão Telethon incompleta/corrompida em %s; removendo para recriar.", p)
    for suffix in ("", "-wal", "-shm", "-journal"):
        target = Path(str(p) + suffix)
        try:
            if target.exists():
                target.unlink()
        except OSError as e:
            log.warning("Não foi possível remover %s: %s", target, e)


class _Cancelled(Exception):
    """O usuário cancelou o login (ask_* retornou None)."""


class _LoginFailed(Exception):
    """Login não concluído; a mensagem é legível para o usuário."""


class _CallbackLogHandler(logging.Handler):
    """Repassa registros de log (INFO+) como uma linha legível, sem traceback."""

    def __init__(self, callback: Callable[[str], None]) -> None:
        super().__init__(level=logging.INFO)
        self._callback = callback

    def format(self, record: logging.LogRecord) -> str:
        when = time.strftime("%H:%M:%S", time.localtime(record.created))
        line = f"{when} {record.levelname} {record.getMessage()}"
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            line += f" ({type(exc).__name__}: {exc})"
        return line

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._callback(self.format(record))
        except Exception:  # noqa: BLE001 - nunca propagar para quem logou
            pass


class BotService:
    def __init__(self,
                 on_state: Callable[[str, str], None],
                 on_log: Callable[[str], None] | None = None,
                 on_new_offers: Callable[[int], None] | None = None,
                 ) -> None:
        self._on_state = on_state
        self._on_log = on_log
        self._on_new_offers = on_new_offers
        self._state = STATE_STOPPED
        self._account_name: str | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._stop_requested = False
        self._cancel_sent = False      # task.cancel já agendado (stop() só cancela uma vez)
        self._reached_connected = False
        self._log_handler: _CallbackLogHandler | None = None
        if on_log is not None:
            self._install_log_handler(on_log)

    # ------------------------------------------------------------ propriedades
    @property
    def state(self) -> str:
        return self._state

    @property
    def account_name(self) -> str | None:
        return self._account_name

    # ------------------------------------------------------------ callbacks
    def _install_log_handler(self, on_log: Callable[[str], None]) -> None:
        self._log_handler = _CallbackLogHandler(on_log)
        for name in FORWARDED_LOGGERS:
            lg = logging.getLogger(name)
            if lg.getEffectiveLevel() > logging.INFO:
                lg.setLevel(logging.INFO)
            lg.addHandler(self._log_handler)

    def close(self) -> None:
        """Remove os handlers de log instalados por este serviço (idempotente).

        Chame ao encerrar a aplicação, depois de stop(); não para o serviço."""
        handler, self._log_handler = self._log_handler, None
        if handler is None:
            return
        for name in FORWARDED_LOGGERS:
            logging.getLogger(name).removeHandler(handler)

    def _set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        try:
            self._on_state(state, detail)
        except Exception:  # noqa: BLE001
            log.debug("Erro no callback on_state", exc_info=True)

    def _new_offers(self, n: int) -> None:
        if self._on_new_offers is None or n <= 0:
            return
        try:
            self._on_new_offers(n)
        except Exception:  # noqa: BLE001
            log.debug("Erro no callback on_new_offers", exc_info=True)

    # ------------------------------------------------------------ ciclo de vida
    def start(self,
              ask_phone: Callable[[], str | None],
              ask_code: Callable[[], str | None],
              ask_password: Callable[[], str | None]) -> None:
        """Inicia o monitor numa thread daemon. Não bloqueia. Ignora se já está rodando."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_requested = False
            self._cancel_sent = False
            self._loop = None
            self._task = None
            self._thread = threading.Thread(
                target=self._thread_main, args=(ask_phone, ask_code, ask_password),
                name="BotService", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Desconecta e encerra a thread (idempotente; espera até ~10s).

        Cancela a task do serviço UMA vez só: um segundo stop() não interrompe o
        client.disconnect() da limpeza. on_state é chamado fora do _lock."""
        notify_stopped = False
        with self._lock:
            thread = self._thread
            running = thread is not None and thread.is_alive()
            if not running:
                if self._state != STATE_STOPPED:
                    self._account_name = None
                    notify_stopped = True
            else:
                self._stop_requested = True
                loop, task = self._loop, self._task
                if (not self._cancel_sent and loop is not None and task is not None
                        and not loop.is_closed()):
                    try:
                        loop.call_soon_threadsafe(task.cancel)
                        self._cancel_sent = True
                    except RuntimeError:
                        pass  # loop já encerrou
        if notify_stopped:
            self._set_state(STATE_STOPPED, "")
        if not running:
            return
        if threading.current_thread() is not thread:
            thread.join(STOP_TIMEOUT)
            if thread.is_alive():
                log.warning("O monitor do Telegram não encerrou em %.0fs.", STOP_TIMEOUT)

    def send_test_notification(self) -> concurrent.futures.Future[bool]:
        """Agenda notifier.send_notification no loop do serviço (ou num loop temporário).

        Checagem e agendamento sob o _lock: _thread_main tira o loop de self._loop (sob o
        mesmo lock) ANTES de encerrá-lo, e o que já estava agendado é concluído ou
        cancelado na limpeza — o future sempre termina."""
        with self._lock:
            loop = self._loop
            if loop is not None and loop.is_running() and not loop.is_closed():
                coro = notifier.send_notification(TEST_MESSAGE)
                try:
                    return asyncio.run_coroutine_threadsafe(coro, loop)
                except RuntimeError:
                    coro.close()  # loop encerrou nesse meio tempo
        future: concurrent.futures.Future[bool] = concurrent.futures.Future()

        def worker() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(asyncio.run(notifier.send_notification(TEST_MESSAGE)))
            except BaseException as e:  # noqa: BLE001
                future.set_exception(e)

        threading.Thread(target=worker, name="BotService-test", daemon=True).start()
        return future

    # ------------------------------------------------------------ thread do serviço
    def _thread_main(self, ask_phone, ask_code, ask_password) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        final_state, final_detail = STATE_STOPPED, ""
        try:
            task = loop.create_task(self._run(ask_phone, ask_code, ask_password))
            with self._lock:
                self._loop, self._task = loop, task
                if self._stop_requested:
                    task.cancel()
                    self._cancel_sent = True
            try:
                final_state, final_detail = loop.run_until_complete(task)
            except asyncio.CancelledError:
                final_state, final_detail = STATE_STOPPED, ""
            except Exception as e:  # noqa: BLE001
                log.exception("Erro inesperado no monitor do Telegram")
                final_state, final_detail = STATE_ERROR, f"Erro inesperado: {e}"
        finally:
            with self._lock:
                # A partir daqui send_test_notification não agenda mais neste loop.
                self._loop, self._task = None, None
            try:
                # Executa callbacks agendados antes (ex.: criação da task de teste) para
                # que _cancel_pending os veja e os conclua/cancele.
                loop.run_until_complete(asyncio.sleep(0))
                _cancel_pending(loop)
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:  # noqa: BLE001
                pass
            asyncio.set_event_loop(None)
            loop.close()
            if self._stop_requested:
                final_state, final_detail = STATE_STOPPED, ""
            self._account_name = None
            self._set_state(final_state, final_detail)

    async def _ask(self, func: Callable[[], str | None]) -> str:
        """Chama um ask_* (que bloqueia) sem travar o event loop; None = cancelado.

        Roda numa thread daemon auxiliar para que stop() funcione mesmo com um diálogo
        de login aberto."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()

        def worker() -> None:
            try:
                result, error = func(), None
            except BaseException as e:  # noqa: BLE001
                result, error = None, e

            def deliver() -> None:
                if future.done():
                    return
                if error is not None:
                    future.set_exception(error)
                else:
                    future.set_result(result)
            try:
                loop.call_soon_threadsafe(deliver)
            except RuntimeError:
                pass  # loop já foi fechado (serviço parado)

        threading.Thread(target=worker, name="BotService-ask", daemon=True).start()
        value = await future
        if value is None:
            raise _Cancelled()
        return str(value)

    async def _run(self, ask_phone, ask_code, ask_password) -> tuple[str, str]:
        """Corpo do serviço (supervisor). Retorna o estado final (estado, detalhe).

        Cada tentativa (_session) cria um cliente novo com a MESMA sessão (só pede login
        se ela não estiver autorizada). Se a conexão cair por rede, espera
        RECONNECT_MIN..RECONNECT_MAX (exponencial) e tenta de novo; stop() cancela a task
        e interrompe a espera na hora."""
        if not config.is_telegram_configured():
            return STATE_ERROR, main.NOT_CONFIGURED_MSG
        self._set_state(STATE_CONNECTING, "")
        await asyncio.to_thread(db.get_conn)
        delay = RECONNECT_MIN
        while True:
            self._reached_connected = False
            try:
                result = await self._session(ask_phone, ask_code, ask_password)
            except Exception as e:  # noqa: BLE001
                if not is_network_error(e):
                    raise
                log.warning("Conexão com o Telegram perdida (%s: %s)", type(e).__name__, e)
                result = None
            if result is not None:
                return result
            if self._stop_requested:
                return STATE_STOPPED, ""
            if self._reached_connected:
                delay = RECONNECT_MIN  # chegou a conectar: recomeça do mínimo
            log.warning("Desconectado do Telegram. Reconectando em %ss...", _fmt_seconds(delay))
            self._set_state(STATE_CONNECTING, f"Reconectando em {_fmt_seconds(delay)}s...")
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)
            self._set_state(STATE_CONNECTING, "Reconectando...")

    async def _session(self, ask_phone, ask_code, ask_password) -> tuple[str, str] | None:
        """Uma conexão completa. Retorna o estado final, ou None se a conexão caiu (o
        supervisor reconecta). Erros de rede propagam (o supervisor também reconecta)."""
        # O cliente é criado DENTRO do loop desta thread.
        _ensure_valid_telethon_session(config.TELEGRAM_SESSION)
        client = TelegramClient(config.TELEGRAM_SESSION, config.TELEGRAM_API_ID,
                                config.TELEGRAM_API_HASH, **main.CLIENT_KWARGS)
        try:
            try:
                await client.connect()
            except Exception as e:  # noqa: BLE001
                if is_network_error(e):
                    raise
                log.error("Falha ao conectar ao Telegram: %s", e)
                return STATE_ERROR, f"Não foi possível conectar ao Telegram: {e}"
            if not await client.is_user_authorized():
                self._set_state(STATE_LOGIN, "")
                try:
                    await self._login(client, ask_phone, ask_code, ask_password)
                except _Cancelled:
                    log.info("Login cancelado pelo usuário.")
                    return STATE_STOPPED, ""
                except _LoginFailed as e:
                    return STATE_ERROR, str(e)
            me = await client.get_me()
            if me is None:
                return STATE_ERROR, "Não foi possível obter a sua conta do Telegram."
            if getattr(me, "bot", False):
                try:
                    await client.log_out()  # apaga a sessão de bot
                except Exception:  # noqa: BLE001
                    log.exception("Erro ao sair da sessão de bot")
                log.error(main.BOT_SESSION_MSG)
                return STATE_ERROR, main.BOT_SESSION_MSG
            self._account_name = (get_display_name(me) or getattr(me, "username", None)
                                  or getattr(me, "phone", None) or str(getattr(me, "id", "")))
            self._reached_connected = True
            self._set_state(STATE_CONNECTED, self._account_name)
            await main.run_client(
                client, me,
                on_new_offers=self._new_offers,
                backfill_progress=lambda i, n: self._set_state(STATE_SYNCING, f"grupo {i}/{n}"),
                on_backfill_done=self._backfill_done,
            )
            if self._stop_requested:
                return STATE_STOPPED, ""
            return None  # conexão caiu: o supervisor reconecta
        finally:
            await _disconnect(client)

    def _backfill_done(self) -> None:
        if self._state == STATE_SYNCING and not self._stop_requested:
            self._set_state(STATE_CONNECTED, self._account_name or "")

    def _login_error(self, message: str) -> None:
        log.warning(message)
        self._set_state(STATE_ERROR, message)

    async def _login(self, client, ask_phone, ask_code, ask_password) -> None:
        """Login interativo. Levanta _Cancelled (usuário cancelou) ou _LoginFailed."""
        try:
            await self._login_flow(client, ask_phone, ask_code, ask_password)
        except FloodWaitError as e:
            raise _LoginFailed(flood_wait_msg(e.seconds)) from None
        except ApiIdInvalidError:
            raise _LoginFailed(API_ID_INVALID_MSG) from None
        except PhoneNumberBannedError:
            raise _LoginFailed(PHONE_BANNED_MSG) from None
        except PhoneNumberInvalidError:  # no sign_in (no send_code_request pede de novo)
            raise _LoginFailed(main.INVALID_PHONE_MSG) from None

    async def _login_flow(self, client, ask_phone, ask_code, ask_password) -> None:
        phone = None
        for _ in range(MAX_ATTEMPTS):
            value = await self._ask(ask_phone)
            if main.looks_like_bot_token(value):
                self._login_error(main.BOT_TOKEN_AS_PHONE_MSG)
            elif (phone := main.normalize_phone(value)) is None:
                self._login_error(main.INVALID_PHONE_MSG)
            else:
                try:
                    self._set_state(STATE_LOGIN, "")
                    await client.send_code_request(phone)
                    break
                except PhoneNumberInvalidError:
                    phone = None
                    self._login_error(main.INVALID_PHONE_MSG)
            self._set_state(STATE_LOGIN, "")
        else:
            raise _LoginFailed("Telefone inválido: tentativas esgotadas.")

        for _ in range(MAX_ATTEMPTS):
            code = "".join((await self._ask(ask_code)).split())
            try:
                await client.sign_in(phone=phone, code=code)
                return
            except PhoneCodeInvalidError:
                self._login_error("Código inválido. Confira o código recebido no Telegram.")
                self._set_state(STATE_LOGIN, "")
            except PhoneCodeExpiredError:
                raise _LoginFailed("O código expirou. Inicie o login de novo.") from None
            except SessionPasswordNeededError:
                await self._login_password(client, ask_password)
                return
        raise _LoginFailed("Código inválido: tentativas esgotadas.")

    async def _login_password(self, client, ask_password) -> None:
        for _ in range(MAX_ATTEMPTS):
            password = await self._ask(ask_password)
            try:
                await client.sign_in(password=password)
                return
            except PasswordHashInvalidError:
                self._login_error("Senha de verificação em duas etapas incorreta.")
                self._set_state(STATE_LOGIN, "")
        raise _LoginFailed("Senha incorreta: tentativas esgotadas.")


async def _disconnect(client) -> None:
    """client.disconnect() protegido contra cancelamento (stop() durante a limpeza) e com
    tempo máximo. Não levanta exceção comum; um cancelamento recebido enquanto espera é
    repassado só depois que o disconnect termina."""
    try:
        task = asyncio.ensure_future(client.disconnect())
    except Exception:  # noqa: BLE001
        return
    cancelled = False
    while True:
        try:
            await asyncio.wait_for(asyncio.shield(task), DISCONNECT_TIMEOUT)
            break
        except asyncio.CancelledError:
            if cancelled or task.done():
                raise
            cancelled = True  # termina o disconnect e depois repassa o cancelamento
        except Exception:  # noqa: BLE001 (inclui TimeoutError)
            log.debug("Erro/tempo esgotado ao desconectar", exc_info=True)
            break
    if cancelled:
        raise asyncio.CancelledError()


def _cancel_pending(loop: asyncio.AbstractEventLoop) -> None:
    pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
    for t in pending:
        t.cancel()
    if pending:
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
