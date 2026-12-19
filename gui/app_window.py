"""Janela principal: cabeçalho Radar de Preços, abas (Buscar, Alertas, Configurações, Log)."""
from __future__ import annotations

import logging
import os
import time
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image

from gui import theme
from gui.alerts_tab import AlertsTab
from gui.dialogs import LoginDialog, NewAlertDialog, RecordPriceDialog
from gui.dispatcher import UiDispatcher
from gui.helpers import RUNNING_STATES, LogBuffer, state_text, stats_text
from gui.login_bridge import LoginBridge
from gui.search_tab import SearchTab
from gui.settings_tab import SettingsTab

log = logging.getLogger(__name__)

STATS_MS = 10_000
THEME_POLL_MS = 2_000
STOP_TIMEOUT_MS = 15_000
LOGIN_ERROR_TTL = 120  # s: erro de login mostrado no próximo diálogo
TAB_SEARCH, TAB_ALERTS, TAB_SETTINGS, TAB_LOG = "Buscar", "Alertas", "Configurações", "Log"


class AppWindow(ctk.CTk):
    def __init__(self, backend, autostart: bool = True):
        super().__init__()
        self.backend = backend
        self.dispatcher = UiDispatcher()
        self.bridge = LoginBridge(self.dispatcher.post, self._prompt)
        self.logbuf = LogBuffer()
        self._state = "parado"
        self._closing = False
        self._stopping = False
        self._dialogs: list[LoginDialog] = []
        self._login_error: tuple[str, float] | None = None
        self._pending_error: str | None = None  # último "erro"; vira _login_error se o
        # próximo estado for "aguardando_login" (erro do fluxo de login)
        self._stats_pending = False
        self._mode = ctk.get_appearance_mode()

        self.title(f"{theme.RADAR_TITLE} · {theme.APP_TITLE}")
        self.geometry("1260x820")
        self.minsize(980, 640)
        self.configure(fg_color=theme.BG_APP)
        self._set_icon()
        theme.style_treeview(self)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_header()
        self._build_tabs()

        self.service = backend.create_service(
            on_state=lambda s, d="": self.dispatcher.post(lambda: self._on_state(s, d)),
            on_log=lambda line: self.dispatcher.post(lambda: self._append_log(line)),
            on_new_offers=lambda n: self.dispatcher.post(lambda: self._on_new_offers(n)),
        )
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.dispatcher.attach(self)
        self._on_state(getattr(self.service, "state", "parado") or "parado", "")
        self.alerts_tab.reload()
        self._stats_tick()
        self.after(THEME_POLL_MS, self._theme_tick)
        self.after(300, lambda: self._startup(autostart))

    # ---------------------------------------------------------------- layout
    def _set_icon(self) -> None:
        icon = theme.resource_path(theme.ICON_PATH)
        if icon.exists():
            try:
                self.iconbitmap(str(icon))
                # O CTk redefine o ícone após ~200 ms; reaplica depois disso.
                self.after(300, lambda: self.iconbitmap(str(icon)))
            except Exception:  # noqa: BLE001
                log.debug("Não foi possível definir o ícone", exc_info=True)

    @staticmethod
    def _header_image():
        try:
            img = Image.open(theme.resource_path(theme.ICON_PATH))
            if (64, 64) in img.info.get("sizes", ()):
                img.size = (64, 64)
            img = img.convert("RGBA")
            return ctk.CTkImage(light_image=img, dark_image=img, size=(22, 22))
        except Exception:  # noqa: BLE001
            return None

    def _build_header(self) -> None:
        head = ctk.CTkFrame(self, fg_color=theme.SURFACE, corner_radius=0, height=68)
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(3, weight=1)

        # Marca Radar de Preços com selo neon lime
        brand = ctk.CTkFrame(head, fg_color="transparent")
        brand.grid(row=0, column=0, padx=(18, 16), pady=12, sticky="w")
        icon_badge = ctk.CTkFrame(
            brand,
            width=36,
            height=36,
            corner_radius=10,
            fg_color=theme.PRIMARY,
        )
        icon_badge.pack(side="left", padx=(0, 10))
        icon_badge.pack_propagate(False)
        hdr_img = self._header_image()
        if hdr_img is not None:
            ctk.CTkLabel(icon_badge, text="", image=hdr_img).pack(expand=True)
        else:
            ctk.CTkLabel(
                icon_badge,
                text="⚡",
                font=theme.font(16, "bold"),
                text_color=theme.PRIMARY_FG,
            ).pack(expand=True)

        title_col = ctk.CTkFrame(brand, fg_color="transparent")
        title_col.pack(side="left")
        ctk.CTkLabel(
            title_col,
            text=theme.RADAR_TITLE,
            font=theme.font_display(18, "bold"),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_col,
            text="Histórico & Alertas",
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        ).pack(anchor="w")

        self.badge = ctk.CTkLabel(
            head,
            text="Parado",
            corner_radius=12,
            height=26,
            width=116,
            text_color="#ffffff",
            font=theme.font(12, "bold"),
            fg_color=theme.STATE_COLORS["parado"],
        )
        self.badge.grid(row=0, column=1, padx=(0, 10))

        info = ctk.CTkFrame(head, fg_color="transparent")
        info.grid(row=0, column=2, sticky="w")
        self.detail = ctk.CTkLabel(
            info,
            text="",
            anchor="w",
            justify="left",
            wraplength=260,
            font=theme.font_body(12),
            text_color=theme.TEXT_SECONDARY,
        )
        self.detail.pack(anchor="w")
        self.account = ctk.CTkLabel(
            info,
            text="",
            anchor="w",
            font=theme.font_caption(11),
            height=16,
            text_color=theme.MUTED_TEXT,
        )
        self.account.pack(anchor="w")

        self.stats = ctk.CTkLabel(
            head,
            text="",
            anchor="e",
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
        )
        self.stats.grid(row=0, column=3, sticky="e", padx=8)

        actions = ctk.CTkFrame(head, fg_color="transparent")
        actions.grid(row=0, column=4, padx=(0, 14), sticky="e")

        self.new_alert_btn = ctk.CTkButton(
            actions,
            text="+ Novo Alerta",
            width=108,
            height=34,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font(12, "bold"),
            command=self._open_new_alert_dialog,
        )
        self.new_alert_btn.pack(side="left", padx=(0, 6))

        self.record_price_btn = ctk.CTkButton(
            actions,
            text="+ Registrar Preço",
            width=124,
            height=34,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font(12, "bold"),
            command=self._open_record_price_dialog,
        )
        self.record_price_btn.pack(side="left", padx=(0, 6))

        self.connect_btn = ctk.CTkButton(
            actions,
            text="Conectar",
            width=108,
            height=34,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.INPUT_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font(13, "bold"),
            command=self.toggle_connect,
        )
        self.connect_btn.pack(side="left")

        # Linha divisória sutil abaixo do cabeçalho
        ctk.CTkFrame(head, height=1, fg_color=theme.CARD_BORDER).grid(
            row=1, column=0, columnspan=5, sticky="ew"
        )

    def _build_tabs(self) -> None:
        self.tabs = ctk.CTkTabview(
            self,
            anchor="nw",
            fg_color=theme.BG_APP,
            segmented_button_fg_color=theme.SURFACE,
            segmented_button_selected_color=("#65a30d", "#1e2e16"),
            segmented_button_selected_hover_color=("#4d7c0f", "#273c1d"),
            segmented_button_unselected_color=theme.SURFACE,
            segmented_button_unselected_hover_color=theme.CARD_HOVER,
            text_color=("#ffffff", "#f3f4f6"),
            segmented_button_font=theme.font(14, "bold"),
        )
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=14, pady=(6, 12))
        for name in (TAB_SEARCH, TAB_ALERTS, TAB_SETTINGS, TAB_LOG):
            tab = self.tabs.add(name)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
        self.search_tab = SearchTab(
            self.tabs.tab(TAB_SEARCH),
            self.backend,
            self.dispatcher,
            on_create_alert=self._create_alert_from_search,
            on_record_price=self._open_record_price_dialog,
        )
        self.search_tab.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.alerts_tab = AlertsTab(
            self.tabs.tab(TAB_ALERTS),
            self.backend,
            self.dispatcher,
            get_service=lambda: self.service,
        )
        self.alerts_tab.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.settings_tab = SettingsTab(
            self.tabs.tab(TAB_SETTINGS),
            self.backend,
            on_saved=self._on_settings_saved,
        )
        self.settings_tab.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self._build_log_tab(self.tabs.tab(TAB_LOG))
        self.tabs.set(TAB_SEARCH)

    def _build_log_tab(self, tab) -> None:
        tab.grid_rowconfigure(0, weight=1)
        self.log_box = ctk.CTkTextbox(
            tab,
            font=theme.font_mono(12),
            fg_color=theme.SURFACE,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_SECONDARY,
            wrap="word",
            state="disabled",
        )
        self.log_box.grid(row=0, column=0, sticky="nsew", padx=6, pady=(6, 0))
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.grid(row=1, column=0, sticky="ew", padx=6, pady=6)
        ctk.CTkLabel(
            row,
            text="Últimas 500 linhas. O log completo fica em bot.log.",
            text_color=theme.MUTED_TEXT,
            font=theme.font_caption(11),
        ).pack(side="left")
        ctk.CTkButton(
            row,
            text="Abrir bot.log",
            width=120,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            command=self._open_log_file,
        ).pack(side="right")
        ctk.CTkButton(
            row,
            text="Limpar",
            width=90,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.INPUT_BORDER,
            text_color=theme.MUTED_TEXT,
            command=self._clear_log,
        ).pack(side="right", padx=8)

    # ---------------------------------------------------------------- diálogos rápidos
    def _open_new_alert_dialog(self, initial_query: str = "", initial_price: str = "") -> None:
        NewAlertDialog(
            self,
            initial_query=initial_query,
            initial_price=initial_price,
            on_submit=self._submit_new_alert,
        )

    def _submit_new_alert(self, query: str, max_price: float) -> None:
        add_fn = getattr(self.backend, "add_alert", None) or getattr(
            self.backend, "create_alert", None
        )
        if not callable(add_fn):
            messagebox.showwarning("Alertas", "Função de alerta indisponível.", parent=self)
            return
        self.dispatcher.run_async(
            lambda: add_fn(query, max_price),
            on_done=lambda _id: self._after_alert_added(),
            on_error=lambda exc: messagebox.showerror(
                "Alertas", f"Não foi possível criar o alerta:\n{exc}", parent=self
            ),
            name="gui-add-alert",
        )

    def _after_alert_added(self) -> None:
        self.alerts_tab.reload()

    def _open_record_price_dialog(self, initial_title: str = "") -> None:
        RecordPriceDialog(
            self,
            initial_title=initial_title,
            on_submit=self._submit_record_price,
        )

    def _submit_record_price(self, title: str, price_raw: str, store: str, link: str) -> None:
        record_fn = getattr(self.backend, "record_price", None)
        if not callable(record_fn):
            messagebox.showinfo(
                "Registrar Preço",
                "Registro manual indisponível neste backend.",
                parent=self,
            )
            return
        self.dispatcher.run_async(
            lambda: record_fn(title, price_raw, store=store or "Manual", link=link or None),
            on_done=lambda _id: self._after_price_recorded(title),
            on_error=lambda exc: messagebox.showerror(
                "Registrar Preço", f"Não foi possível registrar o preço:\n{exc}", parent=self
            ),
            name="gui-record-price",
        )

    def _after_price_recorded(self, title: str) -> None:
        self._refresh_stats()
        if hasattr(self.search_tab, "on_price_recorded"):
            self.search_tab.on_price_recorded(title)

    # ---------------------------------------------------------------- inicialização
    def _startup(self, autostart: bool) -> None:
        if not self.backend.is_telegram_configured():
            self.settings_tab.show_banner(True)
            self.tabs.set(TAB_SETTINGS)
            self._append_log("Configure o API ID e o API Hash do Telegram para começar.")
        elif autostart:
            self.connect()
        else:
            self._append_log("Início automático desativado (OFERTAS_NO_AUTOSTART).")

    # ---------------------------------------------------------------- serviço
    def connect(self) -> None:
        if not self.backend.is_telegram_configured():
            messagebox.showwarning("Conectar", "Preencha o API ID e o API Hash do Telegram em "
                                   "Configurações e clique em Salvar.", parent=self)
            self.settings_tab.show_banner(True)
            self.tabs.set(TAB_SETTINGS)
            return
        self._login_error = None
        self._pending_error = None
        try:
            self.service.start(self.bridge.ask_phone, self.bridge.ask_code,
                               self.bridge.ask_password)
        except Exception as exc:  # noqa: BLE001
            log.exception("Falha ao iniciar o monitor")
            self._on_state("erro", str(exc))

    def disconnect(self) -> None:
        self.bridge.cancel_all()
        self._close_dialogs()
        self._stopping = True
        self.connect_btn.configure(state="disabled", text="Desconectando...")
        self.dispatcher.run_async(self.service.stop, on_done=lambda _r: self._after_stop(),
                                  on_error=lambda _e: self._after_stop(), name="gui-stop")

    def _after_stop(self) -> None:
        self._stopping = False
        self._on_state(getattr(self.service, "state", "parado") or "parado", "")

    def toggle_connect(self) -> None:
        if self._state in RUNNING_STATES:
            self.disconnect()
        else:
            self.connect()

    def _prompt(self, kind: str, done) -> None:
        """Roda na thread do Tk (agendado pela LoginBridge)."""
        if self._closing:
            done(None)
            return
        error = None
        if self._login_error and time.monotonic() - self._login_error[1] < LOGIN_ERROR_TTL:
            error = self._login_error[0]
        self._login_error = None
        self.deiconify()
        self.lift()
        self.tabs.set(TAB_SEARCH)
        dialog = LoginDialog(self, kind, done, error=error)
        self._dialogs = [d for d in self._dialogs if not d.answered] + [dialog]

    def _close_dialogs(self) -> None:
        for d in self._dialogs:
            try:
                d.cancel()
            except Exception:  # noqa: BLE001
                pass
        self._dialogs = []

    def _on_state(self, state: str, detail: str) -> None:
        previous, self._state = self._state, state
        pending, self._pending_error = self._pending_error, None
        label = state_text(state)
        self.badge.configure(text=label, fg_color=theme.STATE_COLORS.get(state, "#6b7280"))
        if state == "conectado":
            name = detail or getattr(self.service, "account_name", None) or ""
            self.detail.configure(
                text="Monitorando seus grupos de ofertas",
                text_color=theme.TEXT_SECONDARY,
            )
            self.account.configure(text=f"Conta: {name}" if name else "")
        else:
            self.detail.configure(
                text=detail or "",
                text_color=theme.DANGER if state == "erro" and detail else theme.TEXT_SECONDARY,
            )
            name = getattr(self.service, "account_name", None) or ""
            self.account.configure(text=f"Conta: {name}" if name else "")
        if state == "erro" and detail:
            # Erros de login (telefone/código/senha errados) são seguidos de um novo pedido
            # (erro -> aguardando_login): só então a mensagem vai para o próximo diálogo.
            # Um erro final (sem novo pedido) não fica guardado para um login futuro.
            self._pending_error = detail
            self._append_log(f"ERRO: {detail}")
        elif state == "aguardando_login":
            if previous == "erro" and pending:
                self._login_error = (pending, time.monotonic())
        elif state == "parado":
            self._close_dialogs()
            self._login_error = None
        elif state == "conectado":
            self._login_error = None
        running = state in RUNNING_STATES
        if self._closing:
            return
        if not running:
            self._stopping = False
        if not self._stopping:
            self.connect_btn.configure(text="Desconectar" if running else "Conectar",
                                       state="normal")

    def _on_new_offers(self, n: int) -> None:
        if self._stats_pending:
            return
        self._stats_pending = True
        self.after(1000, self._refresh_stats)

    # ---------------------------------------------------------------- estatísticas/log
    def _refresh_stats(self) -> None:
        self._stats_pending = False
        self.dispatcher.run_async(self.backend.stats,
                                  on_done=lambda s: self.stats.configure(text=stats_text(s)),
                                  name="gui-stats")

    def _stats_tick(self) -> None:
        if self._closing:
            return
        self._refresh_stats()
        self.after(STATS_MS, self._stats_tick)

    def _theme_tick(self) -> None:
        if self._closing:
            return
        mode = ctk.get_appearance_mode()
        if mode != self._mode:
            self._mode = mode
            theme.style_treeview(self)
            self.search_tab.refresh_theme()
        self.after(THEME_POLL_MS, self._theme_tick)

    def _append_log(self, line: str) -> None:
        before = len(self.logbuf)
        self.logbuf.add(line)
        added = str(line).splitlines() or [""]
        box = self.log_box
        box.configure(state="normal")
        box.insert("end", ("\n" if before else "") + "\n".join(added))
        overflow = before + len(added) - len(self.logbuf)
        if overflow > 0:
            box.delete("1.0", f"{overflow + 1}.0")
        box.configure(state="disabled")
        box.see("end")

    def _clear_log(self) -> None:
        self.logbuf = LogBuffer()
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _open_log_file(self) -> None:
        path = self.backend.base_dir / "bot.log"
        if path.exists():
            os.startfile(str(path))  # noqa: S606 (Windows)
        else:
            messagebox.showinfo("Log", "O arquivo bot.log ainda não existe.", parent=self)

    # ---------------------------------------------------------------- integração entre abas
    def _create_alert_from_search(self, query: str, price: float | None) -> None:
        self.alerts_tab.prefill(query, price)
        self.tabs.set(TAB_ALERTS)

    def _on_settings_saved(self) -> None:
        if self._state in RUNNING_STATES:
            messagebox.showinfo("Configurações", "Configurações salvas.\nDesconecte e conecte "
                                "de novo para aplicar as mudanças do Telegram.", parent=self)
        elif self.backend.is_telegram_configured():
            if messagebox.askyesno("Configurações",
                                   "Configurações salvas.\nConectar ao Telegram agora?",
                                   parent=self):
                self.tabs.set(TAB_SEARCH)
                self.connect()
        else:
            messagebox.showinfo("Configurações", "Configurações salvas.", parent=self)

    # ---------------------------------------------------------------- encerramento
    def on_close(self) -> None:
        if self._closing:
            return
        if self._state in RUNNING_STATES and not messagebox.askyesno(
                theme.APP_TITLE, "Encerrar o monitoramento?", parent=self):
            return
        self._closing = True
        self.bridge.cancel_all(close=True)
        self._close_dialogs()
        self.badge.configure(text="Encerrando…", fg_color=theme.STATE_COLORS["conectando"])
        self.connect_btn.configure(state="disabled")
        self.dispatcher.run_async(self.service.stop, on_done=lambda _r: self._destroy(),
                                  on_error=lambda _e: self._destroy(), name="gui-close")
        self.after(STOP_TIMEOUT_MS, self._destroy)

    def _destroy(self) -> None:
        self._closing = True
        self.bridge.cancel_all(close=True)
        self._close_dialogs()
        close = getattr(self.service, "close", None)
        if callable(close):
            try:
                close()  # remove os handlers de log do serviço
            except Exception:  # noqa: BLE001
                log.debug("Erro ao fechar o serviço", exc_info=True)
        self.dispatcher.close()
        try:
            self.update()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.destroy()
        except Exception:  # noqa: BLE001
            pass
