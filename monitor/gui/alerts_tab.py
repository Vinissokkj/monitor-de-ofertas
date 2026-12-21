"""Aba Alertas: lista, criação e remoção de alertas de preço; notificação de teste."""
from __future__ import annotations

from collections.abc import Callable
from tkinter import messagebox, ttk

import customtkinter as ctk

from monitor.gui import theme
from monitor.gui.dispatcher import UiDispatcher
from monitor.gui.helpers import fmt_datetime, fmt_int, fmt_money, parse_price_input, price_to_input

TEST_TIMEOUT_MS = 25_000  # botão "Enviar notificação de teste" volta ao normal após isso


class AlertsTab(ctk.CTkFrame):
    def __init__(self, master, backend, dispatcher: UiDispatcher,
                 get_service: Callable[[], object]):
        super().__init__(master, fg_color="transparent")
        self.backend = backend
        self.dispatcher = dispatcher
        self.get_service = get_service
        self._test_token: object | None = None  # identifica o teste em andamento
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_form()
        self._build_list()
        self._build_actions()

    # ---------------------------------------------------------------- layout
    def _build_form(self) -> None:
        box = ctk.CTkFrame(
            self,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        box.grid(row=0, column=0, sticky="ew")
        box.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(box, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(14, 2))
        ctk.CTkLabel(
            head,
            text="Novo alerta de preço",
            font=theme.font_title(15),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            head,
            text="  Monitoramento em tempo real  ",
            font=theme.font_caption(11, "bold"),
            fg_color=theme.BADGE_INFO_BG,
            text_color=theme.BADGE_INFO_FG,
            corner_radius=999,
            height=22,
        ).pack(side="right")

        ctk.CTkLabel(
            box,
            anchor="w",
            justify="left",
            font=theme.font_body(12),
            text_color=theme.MUTED_TEXT,
            text=("Você recebe uma notificação instantânea quando aparecer uma "
                  "oferta com todas as palavras do produto por até o preço-alvo."),
        ).grid(row=1, column=0, columnspan=3, sticky="ew", padx=18, pady=(0, 2))

        self.query = ctk.CTkEntry(
            box,
            height=40,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Produto (ex.: iphone 15 128gb)",
        )
        self.query.grid(row=2, column=0, sticky="ew", padx=(18, 8), pady=(10, 16))

        self.price = ctk.CTkEntry(
            box,
            height=40,
            width=180,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Preço-alvo (ex.: 3.499,90)",
        )
        self.price.grid(row=2, column=1, padx=(0, 8), pady=(10, 16))

        ctk.CTkButton(
            box,
            text="+ Criar alerta",
            height=40,
            width=140,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font_body(13, "bold"),
            command=self.create,
        ).grid(row=2, column=2, padx=(0, 18), pady=(10, 16))

        self.query.bind("<Return>", lambda _e: self.price.focus_set())
        self.price.bind("<Return>", lambda _e: self.create())

    def _build_list(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=1, column=0, sticky="ew", pady=(16, 6))
        ctk.CTkLabel(
            header,
            text="Alertas ativos",
            font=theme.font_title(15),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(side="left")

        self.count_badge = ctk.CTkLabel(
            header,
            text="  0 ativos  ",
            font=theme.font_caption(11, "bold"),
            fg_color=theme.BADGE_NEUTRAL_BG,
            text_color=theme.BADGE_NEUTRAL_FG,
            corner_radius=999,
            height=22,
        )
        self.count_badge.pack(side="left", padx=(10, 0))

        frame = ctk.CTkFrame(
            self,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        frame.grid(row=2, column=0, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)

        cols = (
            ("id", "ID", 64, "center"),
            ("query", "Produto", 460, "w"),
            ("price", "Preço-alvo", 140, "e"),
            ("created", "Criado em", 160, "w"),
            ("status", "Status", 100, "center"),
        )
        self.tree = ttk.Treeview(
            frame,
            columns=[c[0] for c in cols],
            show="headings",
            selectmode="browse",
        )
        for key, label, width, anchor in cols:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=anchor, stretch=key == "query")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)

        sb = ctk.CTkScrollbar(frame, command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns", padx=(4, 8), pady=8)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Delete>", lambda _e: self.remove_selected())

        self.empty_label = ctk.CTkLabel(
            frame,
            text="Nenhum alerta ativo ainda. Crie um acima para ser avisado.",
            fg_color=theme.CARD_BG,
            text_color=theme.MUTED_TEXT,
            font=theme.font_body(13),
        )

    def _build_actions(self) -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        ctk.CTkButton(
            row,
            text="Remover selecionado",
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            border_width=1,
            border_color=theme.DANGER,
            text_color=theme.DANGER,
            hover_color=theme.BADGE_DANGER_BG,
            font=theme.font_body(12, "bold"),
            command=self.remove_selected,
        ).pack(side="left")

        ctk.CTkButton(
            row,
            text="Atualizar lista",
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_SECONDARY,
            hover_color=theme.CARD_HOVER,
            font=theme.font_body(12),
            command=self.reload,
        ).pack(side="left", padx=8)

        self.test_btn = ctk.CTkButton(
            row,
            text="Enviar notificação de teste",
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            hover_color=theme.CARD_HOVER,
            font=theme.font_body(12, "bold"),
            command=self.send_test,
        )
        self.test_btn.pack(side="right")

    # ---------------------------------------------------------------- ações
    def prefill(self, query: str, price: float | None) -> None:
        self.query.delete(0, "end")
        self.query.insert(0, query)
        self.price.delete(0, "end")
        if price is not None:
            self.price.insert(0, price_to_input(price))
        self.price.focus_set()

    def reload(self) -> None:
        self.dispatcher.run_async(
            self.backend.list_alerts,
            on_done=self._fill,
            on_error=lambda e: messagebox.showerror(
                "Alertas", f"Não foi possível carregar os alertas:\n{e}"
            ),
            name="gui-alerts",
        )

    def _fill(self, alerts) -> None:
        self.tree.delete(*self.tree.get_children())
        for a in alerts:
            self.tree.insert(
                "",
                "end",
                iid=str(a.id),
                values=(
                    a.id,
                    a.query,
                    fmt_money(a.target_price),
                    fmt_datetime(a.created_at),
                    "● Ativo",
                ),
            )
        n = len(alerts)
        if n > 0:
            label = f"  {fmt_int(n)} {'ativo' if n == 1 else 'ativos'}  "
            self.count_badge.configure(
                text=label,
                fg_color=theme.BADGE_SUCCESS_BG,
                text_color=theme.BADGE_SUCCESS_FG,
            )
            self.empty_label.place_forget()
        else:
            self.count_badge.configure(
                text="  0 ativos  ",
                fg_color=theme.BADGE_NEUTRAL_BG,
                text_color=theme.BADGE_NEUTRAL_FG,
            )
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def create(self) -> None:
        query = self.query.get().strip()
        if not query:
            messagebox.showwarning("Novo alerta", "Digite o nome do produto.", parent=self)
            self.query.focus_set()
            return
        price = parse_price_input(self.price.get(), self.backend.parse_price)
        if price is None:
            messagebox.showwarning(
                "Novo alerta",
                "Preço inválido. Exemplos: 3500, 3.500, 3.499,90, R$ 299",
                parent=self,
            )
            self.price.focus_set()
            return
        try:
            alert_id = self.backend.create_alert(query, price)
        except ValueError as exc:
            messagebox.showwarning("Novo alerta", str(exc), parent=self)
            return
        self.query.delete(0, "end")
        self.price.delete(0, "end")
        self.reload()
        messagebox.showinfo(
            "Novo alerta",
            f"Alerta #{alert_id} criado: \"{query}\" até {fmt_money(price)}.",
            parent=self,
        )

    def remove_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Alertas", "Selecione um alerta na lista.", parent=self)
            return
        alert_id = int(sel[0])
        query = self.tree.item(sel[0], "values")[1]
        if not messagebox.askyesno(
            "Remover alerta", f"Remover o alerta #{alert_id} (\"{query}\")?", parent=self
        ):
            return
        if not self.backend.deactivate_alert(alert_id):
            messagebox.showwarning("Alertas", "Alerta não encontrado.", parent=self)
        self.reload()

    def send_test(self) -> None:
        service = self.get_service()
        if service is None:
            messagebox.showwarning("Teste", "O monitor não está disponível.", parent=self)
            return
        self.test_btn.configure(state="disabled", text="Enviando...")
        token = self._test_token = object()
        try:
            future = service.send_test_notification()
        except Exception as exc:  # noqa: BLE001
            self._test_result(None, exc)
            return
        # Rede de segurança: se o future nunca terminar, o botão não fica preso.
        self.after(TEST_TIMEOUT_MS, lambda: self._test_timeout(token))
        future.add_done_callback(
            lambda f: self.dispatcher.post(lambda: self._from_future(f, token))
        )

    def _test_timeout(self, token) -> None:
        if token is not self._test_token:
            return  # já respondido
        self._test_token = None
        self._reset_test_btn()
        messagebox.showerror(
            "Teste",
            "Tempo esgotado: a notificação de teste não respondeu "
            f"em {TEST_TIMEOUT_MS // 1000}s. Confira a conexão e o bot.log.",
            parent=self,
        )

    def _from_future(self, future, token=None) -> None:
        if token is not None and token is not self._test_token:
            return  # chegou depois do tempo esgotado
        if future.cancelled():
            self._test_result(None, RuntimeError("envio cancelado (o monitor foi desligado)"))
            return
        try:
            self._test_result(bool(future.result()), None)
        except Exception as exc:  # noqa: BLE001
            self._test_result(None, exc)

    def _reset_test_btn(self) -> None:
        self.test_btn.configure(state="normal", text="Enviar notificação de teste")

    def _test_result(self, ok: bool | None, exc: BaseException | None) -> None:
        self._test_token = None
        self._reset_test_btn()
        if ok:
            messagebox.showinfo(
                "Teste",
                "Notificação de teste enviada! Confira o seu Telegram (ou WhatsApp).",
                parent=self,
            )
        else:
            detail = f"\n\nDetalhe: {exc}" if exc else ""
            messagebox.showerror(
                "Teste",
                "Não foi possível enviar a notificação de teste.\n"
                "Confira o token do bot em Configurações e se você já mandou /start "
                "para o seu bot." + detail,
                parent=self,
            )
