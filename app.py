"""Monitor de Ofertas — interface gráfica (ponto de entrada do .exe).

Uso:  python app.py
Variáveis de ambiente:
  OFERTAS_NO_AUTOSTART=1  não conecta ao Telegram automaticamente ao abrir.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import traceback
from tkinter import messagebox

import customtkinter as ctk

import config
import main as bot_main
from gui.app_window import AppWindow
from gui.backend import RealBackend

log = logging.getLogger("app")

MUTEX_NAME = r"Local\MonitorDeOfertas.SingleInstance"
ERROR_ALREADY_EXISTS = 183
ALREADY_RUNNING_MSG = "O Monitor de Ofertas já está aberto."

# Mantém o handle do mutex vivo enquanto o processo existir (o Windows o libera ao sair).
_instance_mutex = None


def is_already_running(create_mutex, get_last_error, name: str = MUTEX_NAME) -> tuple[object, bool]:
    """Parte pura da trava de instância única: cria o mutex nomeado e diz se já existia.

    Retorna (handle, já_existia). Recebe as funções da API do Windows para ser testável."""
    handle = create_mutex(None, False, name)
    return handle, bool(handle) and get_last_error() == ERROR_ALREADY_EXISTS


def acquire_single_instance() -> bool:
    """True se esta é a única instância aberta. No-op (sempre True) fora do Windows.

    Duas instâncias brigariam pelo arquivo de sessão do Telethon (ofertas.session)."""
    global _instance_mutex
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        handle, exists = is_already_running(kernel32.CreateMutexW, ctypes.get_last_error)
    except Exception:  # noqa: BLE001 - na dúvida, deixa abrir
        log.warning("Não foi possível criar a trava de instância única", exc_info=True)
        return True
    _instance_mutex = handle
    return not exists


def setup_logging() -> None:
    """Usa o mesmo log do modo console (main.setup_logging -> BASE_DIR/bot.log).

    No .exe sem console (PyInstaller --noconsole) sys.stdout/sys.stderr são None:
    redireciona para os.devnull antes, para o StreamHandler não falhar."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
    bot_main.setup_logging()
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)


def _show_error(exc_type, exc, tb) -> None:
    detail = "".join(traceback.format_exception_only(exc_type, exc)).strip()
    try:
        messagebox.showerror("Monitor de Ofertas — erro inesperado",
                             f"Ocorreu um erro inesperado:\n\n{detail}\n\n"
                             "Detalhes foram gravados no arquivo bot.log.")
    except Exception:  # noqa: BLE001
        pass


def install_exception_hooks(window: AppWindow | None = None) -> None:
    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.error("Erro não tratado", exc_info=(exc_type, exc, tb))
        _show_error(exc_type, exc, tb)

    def thread_hook(args: threading.ExceptHookArgs):
        if args.exc_type is SystemExit:
            return
        log.error("Erro não tratado na thread %s",
                  getattr(args.thread, "name", "?"),
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        if window is not None:
            window.dispatcher.post(
                lambda: _show_error(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook
    if window is not None:
        window.report_callback_exception = excepthook


def _show_already_running() -> None:
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("Monitor de Ofertas", ALREADY_RUNNING_MSG, parent=root)
        root.destroy()
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    if not acquire_single_instance():
        _show_already_running()
        sys.exit(0)
    setup_logging()
    install_exception_hooks()
    log.info("Iniciando interface gráfica (pasta de dados: %s)", config.BASE_DIR)
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    autostart = os.environ.get("OFERTAS_NO_AUTOSTART", "").strip() not in ("1", "true", "sim")
    window = AppWindow(RealBackend(), autostart=autostart)
    install_exception_hooks(window)
    window.mainloop()
    log.info("Interface encerrada")


if __name__ == "__main__":
    main()
