"""Aba Configurações: edita as chaves do .env (config.EDITABLE_KEYS)."""
from __future__ import annotations

import webbrowser
from collections.abc import Callable
from tkinter import messagebox

import customtkinter as ctk

from monitor.gui import theme

SECRET_KEYS = {"TELEGRAM_API_HASH", "TELEGRAM_BOT_TOKEN", "CALLMEBOT_APIKEY",
               "TWILIO_AUTH_TOKEN"}
BACKENDS = ["telegram", "callmebot", "twilio"]

# (título da seção, recolhível?, [(chave, rótulo, ajuda, link)])
SECTIONS = [
    ("Telegram (obrigatório)", False, [
        ("TELEGRAM_API_ID", "API ID", "Número em my.telegram.org → API development tools.",
         "https://my.telegram.org"),
        ("TELEGRAM_API_HASH", "API Hash", "Texto \"App api_hash\" na mesma página.", None),
    ]),
    ("Alertas", False, [
        ("TELEGRAM_BOT_TOKEN", "Token do bot",
         "No Telegram, fale com o @BotFather, envie /newbot e cole o token aqui.",
         "https://t.me/BotFather"),
        ("TELEGRAM_NOTIFY_CHAT_ID", "Chat ID (opcional)",
         "Deixe vazio para receber os alertas você mesmo.", None),
        ("NOTIFY_BACKEND", "Enviar alertas por",
         "telegram (recomendado), callmebot ou twilio (WhatsApp).", None),
    ]),
    ("Histórico", False, [
        ("BACKFILL_DAYS", "Dias de histórico",
         "Quantos dias de mensagens antigas ler dos grupos na primeira execução.", None),
    ]),
    ("WhatsApp (opcional — só para callmebot/twilio)", True, [
        ("WHATSAPP_PHONE", "Telefone", "Com DDI e DDD, ex.: +5521999999999.", None),
        ("CALLMEBOT_APIKEY", "CallMeBot apikey", "Veja as instruções no site do CallMeBot.",
         "https://www.callmebot.com/blog/free-api-whatsapp-messages/"),
        ("TWILIO_ACCOUNT_SID", "Twilio Account SID", "", "https://www.twilio.com/console"),
        ("TWILIO_AUTH_TOKEN", "Twilio Auth Token", "", None),
        ("TWILIO_WHATSAPP_FROM", "Twilio número (from)", "Ex.: whatsapp:+14155238886", None),
    ]),
]

BANNER_TEXT = (
    "Bem-vindo! Para começar, siga 3 passos:\n"
    "1. Entre em my.telegram.org → \"API development tools\", crie um app e copie o API ID e "
    "o API Hash para os campos abaixo.\n"
    "2. (Recomendado) Crie um bot no @BotFather para receber os alertas e cole o token.\n"
    "3. Clique em \"Salvar\" e depois em \"Conectar\" no topo da janela — o programa vai pedir "
    "o seu telefone e o código que chegar no Telegram."
)


def validate(values: dict[str, str]) -> str | None:
    """Mensagem de erro (pt-BR) ou None se os valores estiverem ok."""
    api_id = values.get("TELEGRAM_API_ID", "").strip()
    if api_id and not api_id.isdigit():
        return "O API ID deve conter apenas números."
    days = values.get("BACKFILL_DAYS", "").strip()
    if days and (not days.isdigit() or not 1 <= int(days) <= 365):
        return "Dias de histórico deve ser um número entre 1 e 365."
    backend = values.get("NOTIFY_BACKEND", "").strip()
    if backend and backend not in BACKENDS:
        return "Forma de envio inválida."
    return None


def link_label(master, text: str, url: str) -> ctk.CTkLabel:
    lbl = ctk.CTkLabel(master, text=text, text_color=theme.LINK, cursor="hand2",
                       font=ctk.CTkFont(family=theme.FONT_FAMILY, size=12, underline=True))
    lbl.bind("<Button-1>", lambda _e: webbrowser.open(url))
    return lbl


class SettingsTab(ctk.CTkFrame):
    def __init__(self, master, backend, on_saved: Callable[[], None]):
        super().__init__(master, fg_color="transparent")
        self.backend = backend
        self.on_saved = on_saved
        self.vars: dict[str, ctk.StringVar] = {}
        self.entries: dict[str, ctk.CTkEntry] = {}
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self.banner = ctk.CTkFrame(
            self,
            fg_color=theme.BANNER_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.WARNING,
        )
        ctk.CTkLabel(
            self.banner,
            text=BANNER_TEXT,
            text_color=theme.BANNER_TEXT,
            justify="left",
            anchor="w",
            wraplength=1050,
            font=theme.font_body(13),
        ).pack(fill="x", padx=16, pady=(12, 4))
        links = ctk.CTkFrame(self.banner, fg_color="transparent")
        links.pack(fill="x", padx=16, pady=(0, 10))
        link_label(links, "Abrir my.telegram.org", "https://my.telegram.org").pack(side="left")
        link_label(links, "Abrir @BotFather", "https://t.me/BotFather").pack(side="left", padx=16)

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.grid(row=1, column=0, sticky="nsew")
        self.body.grid_columnconfigure(0, weight=1)
        for i, section in enumerate(SECTIONS):
            self._build_section(i, *section)

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        ctk.CTkLabel(
            bottom,
            text=f"Arquivo: {self.backend.base_dir / '.env'}",
            text_color=theme.MUTED_TEXT,
            font=theme.font_mono(11),
        ).pack(side="left")
        ctk.CTkButton(
            bottom,
            text="Salvar",
            width=140,
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font(14, "bold"),
            command=self.save,
        ).pack(side="right")
        ctk.CTkButton(
            bottom,
            text="Descartar alterações",
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.INPUT_BORDER,
            text_color=theme.MUTED_TEXT,
            command=self.load,
        ).pack(side="right", padx=8)
        self.load()

    # ---------------------------------------------------------------- layout
    def _build_section(self, row: int, title: str, collapsible: bool, fields) -> None:
        keys = set(self.backend.editable_keys)
        fields = [f for f in fields if f[0] in keys]
        if not fields:
            return
        card = ctk.CTkFrame(
            self.body,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        card.grid(row=row, column=0, sticky="ew", pady=(0, 10), padx=(0, 6))
        card.grid_columnconfigure(0, weight=1)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.grid_columnconfigure(1, weight=1)
        if collapsible:
            btn = ctk.CTkButton(
                card,
                text="▸ " + title,
                anchor="w",
                fg_color="transparent",
                text_color=theme.TEXT_PRIMARY,
                hover=False,
                font=theme.font_title(15, "bold"),
            )

            def toggle(b=btn, f=inner):
                if f.winfo_ismapped():
                    f.grid_forget()
                    b.configure(text="▸ " + title)
                else:
                    f.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
                    b.configure(text="▾ " + title)
            btn.configure(command=toggle)
            btn.grid(row=0, column=0, sticky="ew", padx=8, pady=8)
        else:
            ctk.CTkLabel(
                card,
                text=title,
                font=theme.font_title(15, "bold"),
                text_color=theme.TEXT_PRIMARY,
                anchor="w",
            ).grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
            inner.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))
        for r, (key, label, help_text, url) in enumerate(fields):
            self._build_field(inner, r, key, label, help_text, url)

    def _build_field(self, parent, r: int, key: str, label: str, help_text: str,
                     url: str | None) -> None:
        ctk.CTkLabel(
            parent,
            text=label,
            width=170,
            anchor="w",
            text_color=theme.TEXT_SECONDARY,
            font=theme.font_body(13),
        ).grid(row=2 * r, column=0, sticky="w", pady=(6, 0))
        var = ctk.StringVar()
        self.vars[key] = var
        if key == "NOTIFY_BACKEND":
            ctk.CTkOptionMenu(
                parent,
                values=BACKENDS,
                variable=var,
                width=200,
                corner_radius=theme.RADIUS_CONTROL,
                fg_color=theme.SURFACE_ALT,
                button_color=theme.CARD_HOVER,
                button_hover_color=theme.CARD_BORDER,
                text_color=theme.TEXT_PRIMARY,
            ).grid(row=2 * r, column=1, sticky="w", pady=(6, 0))
        else:
            entry = ctk.CTkEntry(
                parent,
                textvariable=var,
                height=34,
                corner_radius=theme.RADIUS_CONTROL,
                fg_color=theme.SURFACE_ALT,
                border_color=theme.INPUT_BORDER,
                text_color=theme.TEXT_PRIMARY,
                show="•" if key in SECRET_KEYS else "",
            )
            entry.grid(row=2 * r, column=1, sticky="ew", pady=(6, 0))
            self.entries[key] = entry
            if key in SECRET_KEYS:
                btn = ctk.CTkButton(
                    parent,
                    text="Mostrar",
                    width=80,
                    height=32,
                    corner_radius=theme.RADIUS_CONTROL,
                    fg_color="transparent",
                    hover_color=theme.CARD_HOVER,
                    border_width=1,
                    border_color=theme.INPUT_BORDER,
                    text_color=theme.MUTED_TEXT,
                )
                btn.configure(command=lambda k=key, b=btn: self._toggle_secret(k, b))
                btn.grid(row=2 * r, column=2, padx=(8, 0), pady=(6, 0))
        helper = ctk.CTkFrame(parent, fg_color="transparent")
        helper.grid(row=2 * r + 1, column=1, columnspan=2, sticky="w")
        if help_text:
            ctk.CTkLabel(
                helper,
                text=help_text,
                text_color=theme.MUTED_TEXT,
                font=theme.font_caption(11),
                height=18,
            ).pack(side="left")
        if url:
            link_label(helper, "abrir", url).pack(side="left", padx=(6, 0))

    def _toggle_secret(self, key: str, button: ctk.CTkButton) -> None:
        entry = self.entries[key]
        hidden = bool(entry.cget("show"))
        entry.configure(show="" if hidden else "•")
        button.configure(text="Ocultar" if hidden else "Mostrar")

    # ---------------------------------------------------------------- dados
    def show_banner(self, visible: bool = True) -> None:
        if visible:
            self.banner.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        else:
            self.banner.grid_forget()

    def load(self) -> None:
        values = self.backend.config_values()
        for key, var in self.vars.items():
            value = values.get(key, "") or ""
            if key == "NOTIFY_BACKEND" and value not in BACKENDS:
                value = "telegram"
            var.set(value)

    def values(self) -> dict[str, str]:
        return {k: v.get().strip() for k, v in self.vars.items()}

    def save(self) -> None:
        values = self.values()
        error = validate(values)
        if error:
            messagebox.showwarning("Configurações", error, parent=self)
            return
        try:
            self.backend.config_update(values)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Configurações", f"Não foi possível salvar:\n{exc}",
                                 parent=self)
            return
        if self.backend.is_telegram_configured():
            self.show_banner(False)
        self.on_saved()
