"""Execução de código na thread do Tk a partir de outras threads.

O Tkinter não é thread-safe: outras threads só colocam funções numa fila
(`post`), e a thread do Tk as executa periodicamente (`drain`, chamado via `after`).
"""
from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable

log = logging.getLogger(__name__)

POLL_MS = 50


class UiDispatcher:
    def __init__(self) -> None:
        self._queue: queue.Queue[Callable[[], Any]] = queue.Queue()
        self._root = None
        self._closed = False

    # ---------------------------------------------------------- qualquer thread
    def post(self, fn: Callable[[], Any]) -> None:
        """Agenda `fn()` na thread do Tk. Nunca lança exceção."""
        if not self._closed:
            self._queue.put(fn)

    def run_async(self, work: Callable[[], Any], on_done: Callable[[Any], Any] | None = None,
                  on_error: Callable[[BaseException], Any] | None = None,
                  name: str = "gui-worker") -> threading.Thread:
        """Roda `work()` numa thread; entrega o resultado (ou erro) na thread do Tk."""
        def runner() -> None:
            try:
                result = work()
            except BaseException as exc:  # noqa: BLE001
                log.exception("Erro em tarefa em segundo plano (%s)", name)
                if on_error is not None:
                    self.post(lambda err=exc: on_error(err))  # `exc` some após o except
                return
            if on_done is not None:
                self.post(lambda: on_done(result))

        t = threading.Thread(target=runner, name=name, daemon=True)
        t.start()
        return t

    # ---------------------------------------------------------- thread do Tk
    def drain(self, limit: int = 200) -> int:
        """Executa as funções pendentes (até `limit`). Retorna quantas executou."""
        n = 0
        while n < limit:
            try:
                fn = self._queue.get_nowait()
            except queue.Empty:
                break
            n += 1
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("Erro ao executar tarefa na interface")
        return n

    def attach(self, root) -> None:
        """Começa a drenar a fila periodicamente no `root` (Tk)."""
        self._root = root
        self._tick()

    def _tick(self) -> None:
        if self._closed or self._root is None:
            return
        self.drain()
        try:
            self._root.after(POLL_MS, self._tick)
        except Exception:  # noqa: BLE001 (janela destruída)
            self._closed = True

    def close(self) -> None:
        self._closed = True
