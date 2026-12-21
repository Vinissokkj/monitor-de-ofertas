"""Diálogos modais (login do Telegram, detalhes de histórico, novo alerta e registro de preço)."""
from __future__ import annotations

import inspect
import math
import webbrowser
from collections.abc import Callable, Iterable

import customtkinter as ctk

from monitor.alerts import parse_price as _core_parse_price
from monitor.gui import theme
from monitor.gui.chart import PriceChart
from monitor.gui.helpers import fmt_datetime, fmt_int, fmt_money, parse_price_input
from monitor.gui.login_bridge import PROMPTS


class LoginDialog(ctk.CTkToplevel):
    """Pergunta um texto ao usuário. Não bloqueia: chama `on_answer(texto|None)`."""

    def __init__(self, master, kind: str, on_answer: Callable[[str | None], None],
                 error: str | None = None):
        super().__init__(master)
        spec = PROMPTS[kind]
        self._on_answer = on_answer
        self._answered = False
        self._secret = bool(spec["secret"])

        self.title(str(spec["title"]))
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(padx=24, pady=20, fill="both", expand=True)
        ctk.CTkLabel(body, text=str(spec["title"]), font=theme.font(16, "bold"),
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(body, text=str(spec["text"]), justify="left", anchor="w",
                     wraplength=380, font=theme.font(13)).pack(fill="x", pady=(8, 12))
        if error:
            ctk.CTkLabel(body, text="⚠ " + error, justify="left", anchor="w", wraplength=380,
                         text_color=("#b91c1c", "#f87171"),
                         font=theme.font(12, "bold")).pack(fill="x", pady=(0, 10))

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        self.entry = ctk.CTkEntry(row, width=300, height=36, font=theme.font(14),
                                  placeholder_text=str(spec["placeholder"]),
                                  show="•" if self._secret else "")
        self.entry.pack(side="left", fill="x", expand=True)
        if self._secret:
            self._show_var = ctk.BooleanVar(value=False)
            ctk.CTkCheckBox(row, text="Mostrar", width=70, variable=self._show_var,
                            command=self._toggle_show).pack(side="left", padx=(8, 0))

        buttons = ctk.CTkFrame(body, fg_color="transparent")
        buttons.pack(fill="x", pady=(16, 0))
        ctk.CTkButton(buttons, text="OK", width=110, command=self._ok).pack(side="right")
        ctk.CTkButton(buttons, text="Cancelar", width=110, fg_color="transparent",
                      border_width=1, text_color=theme.MUTED_TEXT,
                      command=self._cancel).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.after(50, self._present)

    def _present(self) -> None:
        try:
            self.update_idletasks()
            m = self.master
            x = m.winfo_rootx() + (m.winfo_width() - self.winfo_width()) // 2
            y = m.winfo_rooty() + (m.winfo_height() - self.winfo_height()) // 3
            self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
            self.lift()
            self.attributes("-topmost", True)
            self.after(300, lambda: self.attributes("-topmost", False))
            self.grab_set()
            self.entry.focus_force()
        except Exception:  # noqa: BLE001 (janela fechada no meio)
            pass

    def _toggle_show(self) -> None:
        self.entry.configure(show="" if self._show_var.get() else "•")

    def _finish(self, value: str | None) -> None:
        if self._answered:
            return
        self._answered = True
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()
        self._on_answer(value)

    def _ok(self) -> None:
        value = self.entry.get()
        if not value.strip():
            self.entry.configure(border_color="#dc2626")
            return
        self._finish(value)

    def _cancel(self) -> None:
        self._finish(None)

    def cancel(self) -> None:
        """Fecha o diálogo como se o usuário tivesse cancelado (ex.: monitor parou)."""
        self._finish(None)

    @property
    def answered(self) -> bool:
        return self._answered


# ------------------------------------------------------------------ utilidades modais
def _center_modal(win: ctk.CTkToplevel, focus_widget=None) -> None:
    try:
        win.update_idletasks()
        m = win.master
        if m is not None and m.winfo_exists():
            x = m.winfo_rootx() + (m.winfo_width() - win.winfo_width()) // 2
            y = m.winfo_rooty() + (m.winfo_height() - win.winfo_height()) // 3
            win.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        win.lift()
        win.grab_set()
        if focus_widget is not None:
            focus_widget.focus_force()
    except Exception:  # noqa: BLE001
        pass


def _close_modal(win: ctk.CTkToplevel) -> None:
    try:
        win.grab_release()
    except Exception:  # noqa: BLE001
        pass
    try:
        win.destroy()
    except Exception:  # noqa: BLE001
        pass


def _invoke_callback(cb: Callable | None, *args) -> None:
    if cb is None:
        return
    try:
        sig = inspect.signature(cb)
        params = [
            p for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                          inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL
                          for p in sig.parameters.values())
        if has_varargs or len(params) >= len(args):
            cb(*args)
        else:
            cb(*args[:len(params)])
    except (TypeError, ValueError):
        cb(*args)


def _extract_kpi_pills(points: list, summary) -> list[tuple[str, str, str]]:
    """Extrai pílulas (rótulo, valor, subtítulo) a partir de `summary` ou `points`."""
    pills: list[tuple[str, str, str]] = []
    if isinstance(summary, dict):
        mapping = [
            ("min_price", "Menor preço"),
            ("min", "Menor preço"),
            ("avg_price", "Preço médio"),
            ("avg", "Preço médio"),
            ("max_price", "Maior preço"),
            ("max", "Maior preço"),
            ("last_price", "Último preço"),
            ("last", "Último preço"),
        ]
        seen_labels: set[str] = set()
        for key, label in mapping:
            if key in summary and label not in seen_labels and summary[key] is not None:
                seen_labels.add(label)
                pills.append((label, fmt_money(float(summary[key])), ""))
        if "count" in summary and summary["count"] is not None:
            pills.append(("Observações", fmt_int(int(summary["count"])), ""))
        return pills[:5]

    if isinstance(summary, (list, tuple)) and summary:
        for w in summary[:3]:
            label = getattr(w, "label", "Período")
            min_p = fmt_money(getattr(w, "min_price", None))
            avg_p = fmt_money(getattr(w, "avg_price", None))
            cnt = getattr(w, "count", 0) or 0
            pills.append((label, min_p, f"média {avg_p} · {fmt_int(int(cnt))} ofertas"))
        return pills

    if points:
        prices = [float(o.price) for o in points]
        pills.append(("Menor preço", fmt_money(min(prices)), ""))
        pills.append(("Preço médio", fmt_money(sum(prices) / len(prices)), ""))
        pills.append(("Último preço", fmt_money(prices[-1]), ""))
        pills.append(("Registros", fmt_int(len(prices)), ""))
    return pills


# ------------------------------------------------------------------ HistoryDetailDialog
class HistoryDetailDialog(ctk.CTkToplevel):
    """Modal com gráfico de histórico, KPIs resumidos, menores ofertas e ações rápidas."""

    def __init__(
        self,
        master,
        *,
        query: str,
        points: Iterable = (),
        summary=None,
        cheapest: Iterable = (),
        target_price: float | None = None,
        on_create_alert: Callable | None = None,
        on_record_price: Callable | None = None,
    ):
        super().__init__(master, fg_color=theme.BG_APP)
        self.query = query
        self._points = list(points or ())
        self._cheapest = list(cheapest or ())
        self._target_price = target_price
        self._on_create_alert = on_create_alert
        self._on_record_price = on_record_price

        self.title(f"Histórico de preços · {query}")
        self.geometry("880x640")
        self.minsize(720, 520)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=20, pady=18)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(2, weight=1)
        container.grid_rowconfigure(3, weight=1)

        # Cabeçalho
        header = ctk.CTkFrame(container, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(0, weight=1)

        title_row = ctk.CTkFrame(header, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_row,
            text=query,
            font=theme.font_display(20),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(side="left")

        if target_price is not None:
            ctk.CTkLabel(
                title_row,
                text=f"  Alvo: {fmt_money(target_price)}  ",
                font=theme.font_caption(11, "bold"),
                fg_color=theme.BADGE_WARNING_BG,
                text_color=theme.BADGE_WARNING_FG,
                corner_radius=999,
                height=24,
            ).pack(side="left", padx=(10, 0))

        actions = ctk.CTkFrame(header, fg_color="transparent")
        actions.grid(row=0, column=1, sticky="e")
        if on_record_price is not None:
            ctk.CTkButton(
                actions,
                text="+ Registrar Preço",
                height=34,
                corner_radius=theme.RADIUS_CONTROL,
                fg_color=theme.SURFACE_ALT,
                hover_color=theme.CARD_HOVER,
                border_width=1,
                border_color=theme.CARD_BORDER,
                text_color=theme.TEXT_PRIMARY,
                font=theme.font_body(12, "bold"),
                command=self._handle_record_price,
            ).pack(side="left", padx=(0, 8))
        if on_create_alert is not None:
            ctk.CTkButton(
                actions,
                text="+ Criar Alerta",
                height=34,
                corner_radius=theme.RADIUS_CONTROL,
                fg_color=theme.PRIMARY,
                hover_color=theme.PRIMARY_HOVER,
                text_color=theme.PRIMARY_FG,
                font=theme.font_body(12, "bold"),
                command=self._handle_create_alert,
            ).pack(side="left")

        # KPI pills
        pills = _extract_kpi_pills(self._points, summary)
        if pills:
            kpi_row = ctk.CTkFrame(container, fg_color="transparent")
            kpi_row.grid(row=1, column=0, sticky="ew", pady=(0, 12))
            for idx, (lbl, val, sub) in enumerate(pills):
                kpi_row.grid_columnconfigure(idx, weight=1, uniform="kpi")
                pill = ctk.CTkFrame(
                    kpi_row,
                    fg_color=theme.CARD_BG,
                    corner_radius=theme.RADIUS_CARD,
                    border_width=1,
                    border_color=theme.CARD_BORDER,
                )
                pill.grid(row=0, column=idx, sticky="nsew",
                          padx=(0 if idx == 0 else 6, 0))
                ctk.CTkLabel(
                    pill, text=lbl, font=theme.font_caption(11),
                    text_color=theme.MUTED_TEXT, anchor="w",
                ).pack(fill="x", padx=12, pady=(8, 0))
                ctk.CTkLabel(
                    pill, text=val, font=theme.font_kpi(18),
                    text_color=theme.PRIMARY if idx == 0 else theme.TEXT_PRIMARY,
                    anchor="w",
                ).pack(fill="x", padx=12, pady=(2, 8 if not sub else 0))
                if sub:
                    ctk.CTkLabel(
                        pill, text=sub, font=theme.font_caption(10),
                        text_color=theme.TEXT_DIM, anchor="w",
                    ).pack(fill="x", padx=12, pady=(0, 8))

        # Gráfico
        self.chart = PriceChart(container)
        self.chart.grid(row=2, column=0, sticky="nsew", pady=(0, 12))
        self._render_chart()

        # Lista de menores ofertas
        cheapest_box = ctk.CTkFrame(
            container,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        cheapest_box.grid(row=3, column=0, sticky="nsew")
        cheapest_box.grid_columnconfigure(0, weight=1)
        cheapest_box.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            cheapest_box,
            text="Menores ofertas encontradas",
            font=theme.font_title(14),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))

        scroll = ctk.CTkScrollableFrame(
            cheapest_box, fg_color="transparent", corner_radius=0, height=130
        )
        scroll.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        scroll.grid_columnconfigure(0, weight=1)

        items = self._cheapest or sorted(self._points, key=lambda o: o.price)[:8]
        if not items:
            ctk.CTkLabel(
                scroll,
                text="Nenhuma oferta registrada para este produto.",
                font=theme.font_body(12),
                text_color=theme.MUTED_TEXT,
            ).grid(row=0, column=0, pady=16)
        else:
            for row_idx, offer in enumerate(items[:12]):
                row_frame = ctk.CTkFrame(
                    scroll,
                    fg_color=theme.SURFACE_ALT if row_idx % 2 == 0 else "transparent",
                    corner_radius=theme.RADIUS_CONTROL,
                )
                row_frame.grid(row=row_idx, column=0, sticky="ew", pady=2)
                row_frame.grid_columnconfigure(0, weight=1)

                title_txt = getattr(offer, "title", self.query)
                store_txt = getattr(offer, "chat_title", "") or "Manual"
                dt_txt = fmt_datetime(getattr(offer, "posted_at", None))
                meta_txt = f"{store_txt} · {dt_txt}"

                info = ctk.CTkFrame(row_frame, fg_color="transparent")
                info.grid(row=0, column=0, sticky="ew", padx=10, pady=6)
                ctk.CTkLabel(
                    info, text=title_txt, font=theme.font_body(12, "bold"),
                    text_color=theme.TEXT_PRIMARY, anchor="w",
                ).pack(fill="x")
                ctk.CTkLabel(
                    info, text=meta_txt, font=theme.font_caption(11),
                    text_color=theme.MUTED_TEXT, anchor="w",
                ).pack(fill="x")

                ctk.CTkLabel(
                    row_frame,
                    text=fmt_money(getattr(offer, "price", None)),
                    font=theme.font_mono(13, "bold"),
                    text_color=theme.PRICE_GOOD,
                ).grid(row=0, column=1, padx=(8, 10))

                link = getattr(offer, "link", None)
                if link:
                    ctk.CTkButton(
                        row_frame,
                        text="Abrir",
                        width=64,
                        height=26,
                        corner_radius=theme.RADIUS_CONTROL,
                        fg_color=theme.CARD_BG,
                        hover_color=theme.CARD_HOVER,
                        border_width=1,
                        border_color=theme.CARD_BORDER,
                        text_color=theme.TEXT_SECONDARY,
                        font=theme.font_caption(11, "bold"),
                        command=lambda url=link: webbrowser.open(url),
                    ).grid(row=0, column=2, padx=(0, 8))

        # Rodapé
        footer = ctk.CTkFrame(container, fg_color="transparent")
        footer.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        ctk.CTkButton(
            footer,
            text="Fechar",
            width=100,
            height=34,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.MUTED_TEXT,
            hover_color=theme.CARD_HOVER,
            command=self._close,
        ).pack(side="right")

        self.bind("<Escape>", lambda _e: self._close())
        self.after(40, lambda: _center_modal(self))

    def _render_chart(self) -> None:
        if not self._points:
            self.chart.clear("Nenhuma oferta nos últimos 30 dias.")
            return
        try:
            sig = inspect.signature(self.chart.show_offers)
            if "target_price" in sig.parameters:
                self.chart.show_offers(self._points, target_price=self._target_price)
                return
        except (TypeError, ValueError):
            pass
        self.chart.show_offers(self._points)

    def _suggested_price(self) -> float | None:
        if self._target_price is not None:
            return self._target_price
        if self._points:
            return min(float(o.price) for o in self._points)
        return None

    def _handle_create_alert(self) -> None:
        _invoke_callback(self._on_create_alert, self.query, self._suggested_price())

    def _handle_record_price(self) -> None:
        _invoke_callback(self._on_record_price, self.query)

    def _close(self) -> None:
        _close_modal(self)


# ------------------------------------------------------------------ NewAlertDialog
class NewAlertDialog(ctk.CTkToplevel):
    """Modal para criar um novo alerta de preço."""

    def __init__(
        self,
        master,
        *,
        initial_query: str = "",
        initial_price: str = "",
        on_submit: Callable[[str, float], None] | None = None,
    ):
        super().__init__(master, fg_color=theme.BG_APP)
        self._on_submit = on_submit

        self.title("Novo alerta de preço")
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        card = ctk.CTkFrame(
            self,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        card.pack(padx=20, pady=18, fill="both", expand=True)

        ctk.CTkLabel(
            card,
            text="Novo alerta de preço",
            font=theme.font_title(16),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(18, 4))
        ctk.CTkLabel(
            card,
            text="Avise quando aparecer uma oferta com preço até o valor-alvo.",
            font=theme.font_caption(12),
            text_color=theme.MUTED_TEXT,
            anchor="w",
            justify="left",
            wraplength=360,
        ).pack(fill="x", padx=20, pady=(0, 14))

        ctk.CTkLabel(
            card, text="Produto", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.query_entry = ctk.CTkEntry(
            card,
            width=360,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Ex.: iphone 15 128gb",
        )
        self.query_entry.pack(fill="x", padx=20, pady=(4, 12))
        if initial_query:
            self.query_entry.insert(0, initial_query)

        ctk.CTkLabel(
            card, text="Preço-alvo (R$)", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.price_entry = ctk.CTkEntry(
            card,
            width=360,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Ex.: 3.499,90",
        )
        self.price_entry.pack(fill="x", padx=20, pady=(4, 8))
        if initial_price:
            self.price_entry.insert(0, str(initial_price))

        self.error_label = ctk.CTkLabel(
            card,
            text="",
            font=theme.font_caption(11, "bold"),
            text_color=theme.DANGER,
            anchor="w",
            wraplength=360,
        )
        self.error_label.pack(fill="x", padx=20, pady=(0, 6))

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(8, 18))
        ctk.CTkButton(
            buttons,
            text="Criar alerta",
            width=130,
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font_body(13, "bold"),
            command=self._submit,
        ).pack(side="right")
        ctk.CTkButton(
            buttons,
            text="Cancelar",
            width=100,
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.MUTED_TEXT,
            hover_color=theme.CARD_HOVER,
            command=self._cancel,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._submit())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.after(40, lambda: _center_modal(self, self.query_entry))

    def _submit(self) -> None:
        self.query_entry.configure(border_color=theme.INPUT_BORDER)
        self.price_entry.configure(border_color=theme.INPUT_BORDER)

        query = self.query_entry.get().strip()
        if not query:
            self.query_entry.configure(border_color=theme.DANGER)
            self.error_label.configure(text="Digite o nome do produto.")
            self.query_entry.focus_set()
            return

        price = parse_price_input(self.price_entry.get(), _core_parse_price)
        if price is None or not math.isfinite(price) or price <= 0:
            self.price_entry.configure(border_color=theme.DANGER)
            self.error_label.configure(
                text="Preço inválido. Exemplos: 3500, 3.499,90, R$ 299"
            )
            self.price_entry.focus_set()
            return

        _close_modal(self)
        if self._on_submit is not None:
            self._on_submit(query, price)

    def _cancel(self) -> None:
        _close_modal(self)


# ------------------------------------------------------------------ RecordPriceDialog
class RecordPriceDialog(ctk.CTkToplevel):
    """Modal para registrar manualmente uma observação de preço."""

    def __init__(
        self,
        master,
        *,
        initial_title: str = "",
        initial_store: str = "Manual",
        initial_link: str = "",
        on_submit: Callable[[str, str, str, str], None] | None = None,
    ):
        super().__init__(master, fg_color=theme.BG_APP)
        self._on_submit = on_submit

        self.title("Registrar preço")
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        card = ctk.CTkFrame(
            self,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        card.pack(padx=20, pady=18, fill="both", expand=True)

        ctk.CTkLabel(
            card,
            text="Registrar preço manualmente",
            font=theme.font_title(16),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(18, 4))
        ctk.CTkLabel(
            card,
            text="Adicione uma observação ao histórico local de ofertas.",
            font=theme.font_caption(12),
            text_color=theme.MUTED_TEXT,
            anchor="w",
            wraplength=380,
        ).pack(fill="x", padx=20, pady=(0, 14))

        ctk.CTkLabel(
            card, text="Produto / Título", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.title_entry = ctk.CTkEntry(
            card,
            width=380,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Ex.: Air Fryer Mondial 4L",
        )
        self.title_entry.pack(fill="x", padx=20, pady=(4, 10))
        if initial_title:
            self.title_entry.insert(0, initial_title)

        ctk.CTkLabel(
            card, text="Preço observado (R$)", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.price_entry = ctk.CTkEntry(
            card,
            width=380,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Ex.: 299,90",
        )
        self.price_entry.pack(fill="x", padx=20, pady=(4, 10))

        ctk.CTkLabel(
            card, text="Loja / Fonte", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.store_entry = ctk.CTkEntry(
            card,
            width=380,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="Manual",
        )
        self.store_entry.pack(fill="x", padx=20, pady=(4, 10))
        if initial_store:
            self.store_entry.insert(0, initial_store)

        ctk.CTkLabel(
            card, text="Link (opcional)", font=theme.font_caption(11, "bold"),
            text_color=theme.TEXT_SECONDARY, anchor="w",
        ).pack(fill="x", padx=20)
        self.link_entry = ctk.CTkEntry(
            card,
            width=380,
            height=38,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            border_color=theme.INPUT_BORDER,
            font=theme.font_body(13),
            placeholder_text="https://...",
        )
        self.link_entry.pack(fill="x", padx=20, pady=(4, 8))
        if initial_link:
            self.link_entry.insert(0, initial_link)

        self.error_label = ctk.CTkLabel(
            card,
            text="",
            font=theme.font_caption(11, "bold"),
            text_color=theme.DANGER,
            anchor="w",
            wraplength=380,
        )
        self.error_label.pack(fill="x", padx=20, pady=(0, 6))

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(8, 18))
        ctk.CTkButton(
            buttons,
            text="Registrar preço",
            width=140,
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font_body(13, "bold"),
            command=self._submit,
        ).pack(side="right")
        ctk.CTkButton(
            buttons,
            text="Cancelar",
            width=100,
            height=36,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color="transparent",
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.MUTED_TEXT,
            hover_color=theme.CARD_HOVER,
            command=self._cancel,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._submit())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.after(40, lambda: _center_modal(self, self.title_entry))

    def _submit(self) -> None:
        self.title_entry.configure(border_color=theme.INPUT_BORDER)
        self.price_entry.configure(border_color=theme.INPUT_BORDER)

        title = self.title_entry.get().strip()
        if not title:
            self.title_entry.configure(border_color=theme.DANGER)
            self.error_label.configure(text="Digite o nome do produto.")
            self.title_entry.focus_set()
            return

        price_raw = self.price_entry.get().strip()
        parsed = parse_price_input(price_raw, _core_parse_price)
        if parsed is None or not math.isfinite(parsed) or parsed <= 0:
            self.price_entry.configure(border_color=theme.DANGER)
            self.error_label.configure(
                text="Preço inválido. Exemplos: 299,90, 3500, R$ 1.299,00"
            )
            self.price_entry.focus_set()
            return

        store = self.store_entry.get().strip() or "Manual"
        link = self.link_entry.get().strip()

        _close_modal(self)
        if self._on_submit is not None:
            self._on_submit(title, price_raw, store, link)

    def _cancel(self) -> None:
        _close_modal(self)
