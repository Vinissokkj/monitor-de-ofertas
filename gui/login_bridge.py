"""Ponte entre os pedidos de login do BotService (thread do serviço) e a interface.

O serviço chama `ask_phone()/ask_code()/ask_password()` na SUA thread e espera que
BLOQUEIEM até o usuário responder. A ponte agenda a abertura do diálogo na thread do
Tk (via `schedule`) e espera a resposta num `threading.Event`.

`prompt(kind, done)` roda na thread do Tk: deve abrir o diálogo SEM bloquear e chamar
`done(texto)` (ou `done(None)` se o usuário cancelar) quando houver resposta.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger(__name__)

PHONE, CODE, PASSWORD = "phone", "code", "password"

PROMPTS: dict[str, dict[str, object]] = {
    PHONE: {
        "title": "Entrar no Telegram — telefone",
        "text": ("Digite o SEU número de telefone do Telegram, com DDI e DDD.\n"
                 "Exemplo: +5521987654321\n"
                 "Sem o +DDI, vale como número do Brasil (+55): 21987654321.\n\n"
                 "Atenção: não é o token do bot — é o telefone da sua conta."),
        "placeholder": "+5521...",
        "secret": False,
    },
    CODE: {
        "title": "Entrar no Telegram — código",
        "text": ("Digite o código que chegou no seu Telegram\n"
                 "(mensagem da conta oficial \"Telegram\" no app do celular ou desktop)."),
        "placeholder": "12345",
        "secret": False,
    },
    PASSWORD: {
        "title": "Entrar no Telegram — senha",
        "text": ("Sua conta tem verificação em duas etapas.\n"
                 "Digite a senha da verificação em duas etapas."),
        "placeholder": "Senha",
        "secret": True,
    },
}

Prompt = Callable[[str, Callable[[str | None], None]], None]
Schedule = Callable[[Callable[[], None]], None]


class _Pending:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.answer: str | None = None

    def resolve(self, answer: str | None) -> None:
        if not self.event.is_set():
            self.answer = answer
            self.event.set()


class LoginBridge:
    def __init__(self, schedule: Schedule, prompt: Prompt,
                 timeout: float | None = None) -> None:
        self._schedule = schedule
        self._prompt = prompt
        self._timeout = timeout
        self._lock = threading.Lock()
        self._pending: set[_Pending] = set()
        self._closed = False

    # Chamados pelo serviço (thread do serviço) -------------------------------
    def ask_phone(self) -> str | None:
        return self.ask(PHONE)

    def ask_code(self) -> str | None:
        return self.ask(CODE)

    def ask_password(self) -> str | None:
        return self.ask(PASSWORD)

    def ask(self, kind: str) -> str | None:
        """Bloqueia até a resposta do usuário. None = cancelado/encerrado/tempo esgotado."""
        if threading.current_thread() is threading.main_thread():
            # Bloquear aqui travaria a interface (o diálogo nunca abriria).
            log.error("LoginBridge.ask chamado na thread da interface; ignorando.")
            return None
        pending = _Pending()
        with self._lock:
            if self._closed:
                return None
            self._pending.add(pending)

        def open_dialog() -> None:
            try:
                self._prompt(kind, pending.resolve)
            except Exception:  # noqa: BLE001
                log.exception("Falha ao abrir diálogo de login")
                pending.resolve(None)

        try:
            self._schedule(open_dialog)
            if not pending.event.wait(self._timeout):
                log.warning("Tempo esgotado esperando resposta de login (%s)", kind)
                pending.resolve(None)
        finally:
            with self._lock:
                self._pending.discard(pending)
        answer = pending.answer
        if answer is not None and kind != PASSWORD:
            answer = answer.strip()
        return answer or None

    # Chamado pela interface ---------------------------------------------------
    def cancel_all(self, close: bool = False) -> None:
        """Libera todos os pedidos pendentes com None (ex.: ao fechar a janela)."""
        with self._lock:
            pend = list(self._pending)
            if close:
                self._closed = True
        for p in pend:
            p.resolve(None)

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)
