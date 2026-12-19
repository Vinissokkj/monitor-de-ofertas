"""Aba Buscar: KPIs do Radar de Preços, busca, filtros, cards de oferta, gráfico e tabela."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Callable

import customtkinter as ctk

from gui import theme
from gui.chart import PriceChart
from gui.dialogs import HistoryDetailDialog, NewAlertDialog
from gui.dispatcher import UiDispatcher
from gui.helpers import (
    EMPTY,
    card_values,
    compute_radar_kpis,
    filter_offers,
    fmt_count,
    offer_rows,
    sort_offers,
)
from gui.suggest_popup import SUGGEST_LIMIT, SuggestPopup
from gui.widgets import KpiCard, OfferCard

DEBOUNCE_MS = 250
CARDS_PAGE_SIZE = 15
CARDS_BATCH_SIZE = 5
COLUMNS = (
    ("date", "Data", 130, False),
    ("price", "Preço", 110, False),
    ("title", "Produto", 470, True),
    ("group", "Grupo", 190, False),
    ("link", "Link", 230, False),
)

FILTER_MODES = {
    "Todos": "all",
    "Em Oferta": "on_sale",
    "Menor Histórico": "lowest",
    "Abaixo do Alvo": "below_target",
}

SORT_MODES = {
    "Recentes": "recent",
    "Menor Preço": "price_asc",
    "Maior Desconto": "discount_desc",
}


class SummaryCard(ctk.CTkFrame):
    def __init__(self, master, title: str):
        super().__init__(
            master,
            fg_color=theme.CARD_BG,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.CARD_BORDER,
        )
        self.title = ctk.CTkLabel(
            self,
            text=title,
            font=theme.font(12, "bold"),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        )
        self.title.pack(fill="x", padx=14, pady=(8, 0))
        self.min = ctk.CTkLabel(
            self,
            text=EMPTY,
            font=theme.font_kpi(22, "bold"),
            text_color=theme.PRICE_GOOD,
            anchor="w",
        )
        self.min.pack(fill="x", padx=14)
        self.where = ctk.CTkLabel(
            self,
            text="",
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
            anchor="w",
        )
        self.where.pack(fill="x", padx=14)
        self.details = ctk.CTkLabel(
            self,
            text="",
            font=theme.font_caption(11),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
        )
        self.details.pack(fill="x", padx=14, pady=(2, 8))
        self.set_empty()

    def set_empty(self) -> None:
        self.min.configure(text=EMPTY)
        self.where.configure(text="nenhuma oferta")
        self.details.configure(text=f"Média {EMPTY} · Maior {EMPTY} · Último {EMPTY}")

    def set_window(self, window) -> None:
        v = card_values(window)
        self.title.configure(text=v.title)
        self.min.configure(text=v.min_price)
        self.where.configure(text=v.min_where if window.count else "nenhuma oferta")
        self.details.configure(
            text=f"Média {v.avg_price} · Maior {v.max_price} · Último {v.last_price} · {v.count}"
        )


class SearchTab(ctk.CTkFrame):
    def __init__(
        self,
        master,
        backend,
        dispatcher: UiDispatcher,
        on_create_alert: Callable[[str, float | None], None],
        on_record_price: Callable[[str], None] | None = None,
    ):
        super().__init__(master, fg_color="transparent")
        self.backend = backend
        self.dispatcher = dispatcher
        self.on_create_alert = on_create_alert
        self.on_record_price = on_record_price
        self._search_gen = 0
        self._suggest_gen = 0
        self._debounce_id: str | None = None
        self._rows = []
        self._view = []
        self._offers = []
        self._last_history = None
        self._sort = ("date", True)
        self._query = ""
        self._min30: float | None = None
        self._avg30: float | None = None
        self._target_price: float | None = None
        self._filter_mode = "all"
        self._card_sort = "recent"
        self._view_mode = "Cards"
        self._rendered_cards: list[OfferCard] = []
        self._render_after_id: str | None = None
        self._render_gen = 0
        self._ordered_offers = []
        self._rendered_count = 0
        self._render_limit = CARDS_PAGE_SIZE
        self._load_more_btn: ctk.CTkButton | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._build_kpis()
        self._build_search_bar()
        self._build_cards()
        self._build_content()
        self._build_suggestions()

        self.bind("<Destroy>", self._on_destroy, add="+")
        self._update_kpis([])
        self.after(120, self.load_recent)

    # ---------------------------------------------------------------- layout
    def _build_kpis(self) -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.kpi_cards: list[KpiCard] = []
        titles = ("Total de Ofertas", "Em Oferta", "Menor Preço Histórico", "Desconto Médio")
        for i, title in enumerate(titles):
            row.grid_columnconfigure(i, weight=1, uniform="kpis")
            card = KpiCard(row, label=title)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            self.kpi_cards.append(card)

    def _build_search_bar(self) -> None:
        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.grid(row=1, column=0, sticky="ew")
        wrap.grid_columnconfigure(0, weight=1)

        bar = ctk.CTkFrame(wrap, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        self.entry = ctk.CTkEntry(
            bar,
            height=42,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE,
            border_color=theme.INPUT_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font(15),
            placeholder_text="Digite um produto (ex.: air fryer mondial)",
        )
        self.entry.grid(row=0, column=0, sticky="ew")

        self.button = ctk.CTkButton(
            bar,
            text="Buscar",
            height=42,
            width=116,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.PRIMARY,
            hover_color=theme.PRIMARY_HOVER,
            text_color=theme.PRIMARY_FG,
            font=theme.font(14, "bold"),
            command=self.search,
        )
        self.button.grid(row=0, column=1, padx=(8, 0))

        self.status = ctk.CTkLabel(
            bar,
            text="",
            width=110,
            font=theme.font_caption(12),
            text_color=theme.MUTED_TEXT,
        )
        self.status.grid(row=0, column=2, padx=(8, 0))

        self.entry.bind("<Return>", self._on_return)
        self.entry.bind("<KeyRelease>", self._on_key)
        self.entry.bind("<Down>", self._on_down)
        self.entry.bind("<Up>", self._on_up)
        self.entry.bind("<Prior>", lambda _e: self._page_selection(-1))
        self.entry.bind("<Next>", lambda _e: self._page_selection(1))
        self.entry.bind("<Escape>", self._on_escape)
        self.entry.bind("<FocusOut>", lambda _e: self.after(180, self._hide_if_unfocused))

        controls = ctk.CTkFrame(wrap, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", pady=(8, 0))

        self.filter_seg = ctk.CTkSegmentedButton(
            controls,
            values=list(FILTER_MODES.keys()),
            fg_color=theme.SURFACE,
            selected_color=("#65a30d", "#1e2e16"),
            selected_hover_color=("#4d7c0f", "#273c1d"),
            unselected_color=theme.SURFACE,
            unselected_hover_color=theme.CARD_HOVER,
            text_color=("#ffffff", "#f3f4f6"),
            font=theme.font_caption(12),
            command=self._on_filter_change,
        )
        self.filter_seg.set("Todos")
        self.filter_seg.pack(side="left")

        self.sort_menu = ctk.CTkOptionMenu(
            controls,
            values=list(SORT_MODES.keys()),
            width=145,
            height=28,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE,
            button_color=theme.CARD_HOVER,
            button_hover_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_caption(12),
            command=self._on_sort_change,
        )
        self.sort_menu.set("Recentes")
        self.sort_menu.pack(side="left", padx=(10, 0))

        self.view_seg = ctk.CTkSegmentedButton(
            controls,
            values=["Cards", "Tabela"],
            fg_color=theme.SURFACE,
            selected_color=("#65a30d", "#1e2e16"),
            selected_hover_color=("#4d7c0f", "#273c1d"),
            unselected_color=theme.SURFACE,
            unselected_hover_color=theme.CARD_HOVER,
            text_color=("#ffffff", "#f3f4f6"),
            font=theme.font_caption(12),
            command=self._on_view_change,
        )
        self.view_seg.set("Cards")
        self.view_seg.pack(side="right")

        self.alert_btn = ctk.CTkButton(
            controls,
            text="🔔 Criar alerta",
            height=28,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_caption(12),
            state="disabled",
            command=self._create_alert,
        )
        self.alert_btn.pack(side="right", padx=(0, 8))

        self.detail_btn = ctk.CTkButton(
            controls,
            text="Gráfico / Histórico",
            height=28,
            corner_radius=theme.RADIUS_CONTROL,
            fg_color=theme.SURFACE_ALT,
            hover_color=theme.CARD_HOVER,
            border_width=1,
            border_color=theme.CARD_BORDER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_caption(12),
            state="disabled",
            command=self._open_current_history_detail,
        )
        self.detail_btn.pack(side="right", padx=(0, 8))

    def _build_cards(self) -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.cards: list[SummaryCard] = []
        for i, title in enumerate(("Últimas 24h", "Últimos 7 dias", "Últimos 30 dias")):
            row.grid_columnconfigure(i, weight=1, uniform="cards")
            card = SummaryCard(row, title)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            self.cards.append(card)

    def _build_content(self) -> None:
        self.content_area = ctk.CTkFrame(self, fg_color="transparent")
        self.content_area.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        self.content_area.grid_columnconfigure(0, weight=1)
        self.content_area.grid_rowconfigure(0, weight=1)

        # Modo Cards (Canvas + ttk.Scrollbar para rolagem leve e sem reentrância no Tk)
        self.cards_pane = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.cards_pane.grid_columnconfigure(0, weight=1)
        self.cards_pane.grid_rowconfigure(0, weight=1)
        self._cards_canvas = tk.Canvas(
            self.cards_pane,
            bg=theme.mode_color(theme.BG_APP),
            highlightthickness=0,
            borderwidth=0,
        )
        self._cards_canvas.grid(row=0, column=0, sticky="nsew")
        cards_sb = ttk.Scrollbar(
            self.cards_pane, orient="vertical", command=self._cards_canvas.yview
        )
        cards_sb.grid(row=0, column=1, sticky="ns")
        self._cards_canvas.configure(yscrollcommand=cards_sb.set)

        self.cards_scroll = ctk.CTkFrame(self._cards_canvas, fg_color=theme.BG_APP)
        self.cards_scroll.grid_columnconfigure(0, weight=1)
        self._cards_win_id = self._cards_canvas.create_window(
            (0, 0), window=self.cards_scroll, anchor="nw"
        )
        self._cards_canvas.bind(
            "<Configure>",
            lambda e: self._cards_canvas.itemconfigure(self._cards_win_id, width=e.width),
        )
        self.cards_pane.bind("<Enter>", self._bind_cards_wheel)
        self.cards_pane.bind("<Leave>", self._unbind_cards_wheel)
        self._empty_cards_lbl = ctk.CTkLabel(
            self.cards_scroll,
            text="Busque um produto acima ou aguarde novas ofertas dos seus grupos.",
            font=theme.font_body(13),
            text_color=theme.MUTED_TEXT,
        )
        self._empty_cards_lbl.grid(row=0, column=0, pady=36)

        # Modo Tabela + Gráfico
        self.table_pane = ctk.CTkFrame(self.content_area, fg_color="transparent")
        self.table_pane.grid_columnconfigure(0, weight=1)
        self.table_pane.grid_rowconfigure(0, weight=3)
        self.table_pane.grid_rowconfigure(2, weight=2)

        self.chart = PriceChart(self.table_pane)
        self.chart.grid(row=0, column=0, sticky="nsew")

        head = ctk.CTkFrame(self.table_pane, fg_color="transparent")
        head.grid(row=1, column=0, sticky="ew", pady=(8, 4))
        self.table_title = ctk.CTkLabel(
            head,
            text="Ofertas dos últimos 30 dias",
            font=theme.font_title(14, "bold"),
            text_color=theme.TEXT_PRIMARY,
        )
        self.table_title.pack(side="left")
        ctk.CTkLabel(
            head,
            text="duplo clique abre o link · botão direito copia",
            font=theme.font_caption(11),
            text_color=theme.MUTED_TEXT,
        ).pack(side="left", padx=10)

        frame = ctk.CTkFrame(self.table_pane, fg_color="transparent")
        frame.grid(row=2, column=0, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            frame,
            columns=[c[0] for c in COLUMNS],
            show="headings",
            selectmode="browse",
            height=6,
        )
        for key, label, width, stretch in COLUMNS:
            self.tree.heading(key, text=label, command=lambda k=key: self._sort_by(k))
            self.tree.column(
                key,
                width=width,
                minwidth=60,
                stretch=stretch,
                anchor="e" if key == "price" else "w",
            )
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Double-1>", self._open_link)
        self.tree.bind("<Return>", self._open_link)
        self.tree.bind("<Button-3>", self._context_menu)
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Abrir link", command=self._open_link)
        self.menu.add_command(label="Copiar link", command=self._copy_link)
        self.menu.add_command(label="Copiar produto", command=self._copy_title)

        self._apply_view_mode()

    def _build_suggestions(self) -> None:
        self.suggest_popup = SuggestPopup(self, self.entry, on_pick=self._pick_title)
        self.suggest_box = self.suggest_popup.listbox

    @property
    def _suggest_visible(self) -> bool:
        return self.suggest_popup.visible

    # ---------------------------------------------------------------- controles de visualização
    def _on_filter_change(self, label: str) -> None:
        self._filter_mode = FILTER_MODES.get(label, "all")
        self._render_cards()

    def _on_sort_change(self, label: str) -> None:
        self._card_sort = SORT_MODES.get(label, "recent")
        self._render_cards()

    def _on_view_change(self, label: str) -> None:
        self._view_mode = label
        self._apply_view_mode()

    def _apply_view_mode(self) -> None:
        if self._view_mode == "Tabela":
            self.cards_pane.grid_forget()
            self.table_pane.grid(row=0, column=0, sticky="nsew")
        else:
            self.table_pane.grid_forget()
            self.cards_pane.grid(row=0, column=0, sticky="nsew")

    # ---------------------------------------------------------------- autocomplete
    _NAV_KEYS = ("Return", "KP_Enter", "Escape", "Up", "Down", "Prior", "Next", "Tab",
                 "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
                 "Left", "Right", "Home", "End")

    def _on_key(self, event) -> None:
        if event.keysym in self._NAV_KEYS:
            return
        if self._debounce_id is not None:
            self.after_cancel(self._debounce_id)
        self._debounce_id = self.after(DEBOUNCE_MS, self._fetch_suggestions)

    def _fetch_suggestions(self) -> None:
        self._debounce_id = None
        text = self.entry.get().strip()
        if len(text) < 2:
            self._hide_suggestions()
            return
        self._suggest_gen += 1
        gen = self._suggest_gen
        self.dispatcher.run_async(
            lambda: self.backend.suggest_titles(text, SUGGEST_LIMIT),
            on_done=lambda items: self._show_suggestions(gen, text, items),
            name="gui-suggest",
        )

    def _show_suggestions(self, gen: int, text: str, items: list[str]) -> None:
        if gen != self._suggest_gen or self.entry.get().strip() != text:
            return
        items = [i for i in (items or []) if i and i.strip()]
        if not items or self.focus_get() is None:
            self._hide_suggestions()
            return
        self.suggest_popup.show(items)

    def _hide_suggestions(self) -> None:
        self.suggest_popup.hide()

    def _hide_if_unfocused(self) -> None:
        try:
            focus = self.focus_get()
        except Exception:  # noqa: BLE001
            focus = None
        if focus is None or not self.suggest_popup.contains(focus):
            self._hide_suggestions()

    def _move_selection(self, delta: int) -> str | None:
        if not self._suggest_visible:
            return None
        self.suggest_popup.move(delta)
        return "break"

    def _page_selection(self, direction: int) -> str | None:
        if not self._suggest_visible:
            return None
        self.suggest_popup.page(direction)
        return "break"

    def _on_down(self, _e):
        return self._move_selection(1)

    def _on_up(self, _e):
        return self._move_selection(-1)

    def _on_escape(self, _e) -> str | None:
        if not self._suggest_visible:
            return None
        self._hide_suggestions()
        return "break"

    def _on_return(self, _e) -> str:
        if self._suggest_visible and self.suggest_popup.selected_index() is not None:
            self.suggest_popup.pick()
        else:
            self.search()
        return "break"

    def _pick_suggestion(self, _e=None) -> None:
        self.suggest_popup.pick()

    def _pick_title(self, title: str) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, title)
        self._hide_suggestions()
        self.entry.focus_set()
        self.search()

    # ---------------------------------------------------------------- busca & recentes
    def load_recent(self) -> None:
        recent_fn = getattr(self.backend, "recent_offers", None)
        if not callable(recent_fn):
            return
        self.dispatcher.run_async(
            lambda: recent_fn(limit=50),
            on_done=self._on_recent_loaded,
            name="gui-recent",
        )

    def _on_recent_loaded(self, offers) -> None:
        if self._query:
            return
        self._offers = list(offers or [])
        self._avg30 = (
            sum(o.price for o in self._offers) / len(self._offers)
            if self._offers
            else None
        )
        self._min30 = min((o.price for o in self._offers), default=None)
        self._target_price = None
        self._update_kpis(self._offers)
        self._render_cards()
        self._rows = offer_rows(self._offers)
        self._render_rows()

    def on_price_recorded(self, title: str) -> None:
        if self._query:
            self.refresh()
        else:
            self.load_recent()

    def set_query(self, text: str) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def search(self) -> None:
        self._hide_suggestions()
        if self._debounce_id is not None:
            self.after_cancel(self._debounce_id)
            self._debounce_id = None
        self._suggest_gen += 1
        query = self.entry.get().strip()
        if not query:
            self.entry.focus_set()
            return
        self._search_gen += 1
        gen = self._search_gen
        self.status.configure(text="⏳ buscando...")
        self.button.configure(state="disabled")
        self.dispatcher.run_async(
            lambda: self.backend.history(query),
            on_done=lambda data: self._show_result(gen, query, data),
            on_error=lambda exc: self._show_error(gen, exc),
            name="gui-search",
        )

    def refresh(self) -> None:
        """Refaz a busca atual (ex.: chegaram ofertas novas)."""
        if self._query and self.button.cget("state") != "disabled":
            self.set_query(self._query)
            self.search()

    def _done(self, gen: int) -> bool:
        if gen != self._search_gen:
            return False
        self.status.configure(text="")
        self.button.configure(state="normal")
        return True

    def _show_error(self, gen: int, exc: BaseException) -> None:
        if self._done(gen):
            self.status.configure(text="erro na busca")
            self.chart.clear(f"Erro ao buscar: {exc}")

    def _matching_target_price(self, query: str) -> float | None:
        list_fn = getattr(self.backend, "list_alerts", None)
        if not callable(list_fn):
            return None
        q = (query or "").strip().lower()
        if not q:
            return None
        try:
            for alert in list_fn():
                aq = (getattr(alert, "query", "") or "").strip().lower()
                if aq and (aq in q or q in aq):
                    return float(alert.target_price)
        except Exception:  # noqa: BLE001
            return None
        return None

    def _show_result(self, gen: int, query: str, data) -> None:
        if not self._done(gen):
            return
        self._query = query
        self._last_history = data
        for card, window in zip(self.cards, data.windows):
            card.set_window(window)
        last_win = data.windows[-1] if data.windows else None
        self._min30 = last_win.min_price if last_win else None
        self._avg30 = last_win.avg_price if last_win else None
        self._target_price = self._matching_target_price(query)
        self._offers = list(data.offers or [])

        if self._offers:
            try:
                self.chart.show_offers(self._offers, target_price=self._target_price)
            except TypeError:
                self.chart.show_offers(self._offers)
        else:
            self.chart.clear(
                f"Nenhuma oferta de \"{query}\" nos últimos 30 dias.\n"
                "Dica: use menos palavras (ex.: \"air fryer\")."
            )

        self._update_kpis(self._offers)
        self._render_cards()
        self._rows = offer_rows(self._offers)
        self._render_rows()
        self.table_title.configure(
            text=f"Ofertas dos últimos 30 dias · {fmt_count(len(self._rows))}"
        )
        self.alert_btn.configure(state="normal")
        self.detail_btn.configure(state="normal" if self._offers else "disabled")

    def _update_kpis(self, offers) -> None:
        kpis = compute_radar_kpis(
            offers,
            avg_ref_price=self._avg30,
            min_historical_price=self._min30,
            target_price=self._target_price,
        )
        for card, kpi in zip(self.kpi_cards, kpis):
            card.title_label.configure(text=kpi.label)
            card.update_kpi(kpi.value, kpi.subtitle, tone=kpi.tone)

    # ---------------------------------------------------------------- cards de oferta
    def _on_destroy(self, event) -> None:
        if event.widget is not self:
            return
        self._cancel_pending_render()
        self._unbind_cards_wheel()

    def _cancel_pending_render(self) -> None:
        if self._render_after_id is not None:
            try:
                self.after_cancel(self._render_after_id)
            except Exception:  # noqa: BLE001
                pass
            self._render_after_id = None

    def _bind_cards_wheel(self, _e=None) -> None:
        try:
            self._cards_canvas.bind_all("<MouseWheel>", self._on_cards_mousewheel)
        except Exception:  # noqa: BLE001
            pass

    def _unbind_cards_wheel(self, _e=None) -> None:
        try:
            self._cards_canvas.unbind_all("<MouseWheel>")
        except Exception:  # noqa: BLE001
            pass

    def _on_cards_mousewheel(self, event) -> None:
        if not self.winfo_exists() or self._view_mode != "Cards":
            return
        delta = int(-1 * (event.delta / 120)) if getattr(event, "delta", 0) else 0
        if delta:
            self._cards_canvas.yview_scroll(delta, "units")

    def _update_cards_scrollregion(self) -> None:
        try:
            self._cards_canvas.update_idletasks()
            self._cards_canvas.configure(scrollregion=self._cards_canvas.bbox("all"))
        except Exception:  # noqa: BLE001
            pass

    def _render_cards(self) -> None:
        self._cancel_pending_render()
        self._render_gen += 1
        gen = self._render_gen

        for card in self._rendered_cards:
            card.destroy()
        self._rendered_cards.clear()
        if self._load_more_btn is not None:
            self._load_more_btn.destroy()
            self._load_more_btn = None

        filtered = filter_offers(
            self._offers,
            mode=self._filter_mode,
            avg_price=self._avg30,
            min_price=self._min30,
            target_price=self._target_price,
        )
        self._ordered_offers = sort_offers(
            filtered, by=self._card_sort, avg_price=self._avg30
        )

        if not self._ordered_offers:
            msg = (
                "Nenhuma oferta corresponde ao filtro selecionado."
                if self._offers
                else "Busque um produto acima ou aguarde novas ofertas dos seus grupos."
            )
            self._empty_cards_lbl.configure(text=msg)
            self._empty_cards_lbl.grid(row=0, column=0, pady=36)
            self._update_cards_scrollregion()
            return

        self._empty_cards_lbl.grid_forget()
        self._rendered_count = 0
        self._render_limit = CARDS_PAGE_SIZE
        self._spark_cache = [
            float(o.price)
            for o in sorted(self._offers, key=lambda x: x.posted_at)[-14:]
        ]
        self._render_next_batch(gen)

    def _render_next_batch(self, gen: int) -> None:
        self._render_after_id = None
        if gen != self._render_gen or not self.winfo_exists():
            return

        target_end = min(self._render_limit, len(self._ordered_offers))
        batch_end = min(self._rendered_count + CARDS_BATCH_SIZE, target_end)
        spark = self._spark_cache if len(self._spark_cache) >= 2 else ()

        for row_idx in range(self._rendered_count, batch_end):
            offer = self._ordered_offers[row_idx]
            card = OfferCard(
                self.cards_scroll,
                offer,
                avg_price=self._avg30,
                min_price=self._min30,
                target_price=self._target_price,
                sparkline_prices=spark,
                on_history=self._open_offer_history,
                on_alert=self._open_offer_alert_dialog,
                on_open=(lambda o: webbrowser.open(o.link))
                if getattr(offer, "link", None)
                else None,
            )
            card.grid(row=row_idx, column=0, sticky="ew", pady=(0, 8), padx=(0, 4))
            self._rendered_cards.append(card)

        self._rendered_count = batch_end
        self._update_cards_scrollregion()

        if self._rendered_count < target_end:
            self._render_after_id = self.after(
                10, lambda g=gen: self._render_next_batch(g)
            )
        elif self._rendered_count < len(self._ordered_offers):
            remaining = len(self._ordered_offers) - self._rendered_count
            self._load_more_btn = ctk.CTkButton(
                self.cards_scroll,
                text=f"Carregar mais ({remaining} restantes)",
                height=34,
                corner_radius=theme.RADIUS_CONTROL,
                fg_color=theme.SURFACE_ALT,
                hover_color=theme.CARD_HOVER,
                border_width=1,
                border_color=theme.CARD_BORDER,
                text_color=theme.TEXT_PRIMARY,
                font=theme.font(12, "bold"),
                command=self._load_more_cards,
            )
            self._load_more_btn.grid(
                row=self._rendered_count, column=0, pady=(4, 12)
            )
            self._update_cards_scrollregion()

    def _load_more_cards(self) -> None:
        if self._load_more_btn is not None:
            self._load_more_btn.destroy()
            self._load_more_btn = None
        self._render_limit += CARDS_PAGE_SIZE
        self._render_next_batch(self._render_gen)

    def _open_current_history_detail(self) -> None:
        if not self._last_history:
            return
        self._show_history_dialog(self._last_history, target_price=self._target_price)

    def _open_offer_history(self, offer) -> None:
        if self._query and self._last_history is not None:
            self._show_history_dialog(self._last_history, target_price=self._target_price)
            return
        title = (getattr(offer, "title", "") or "").strip()
        if not title:
            return
        self.dispatcher.run_async(
            lambda: self.backend.history(title),
            on_done=lambda hist: self._show_history_dialog(
                hist, target_price=self._matching_target_price(title)
            ),
            name="gui-offer-history",
        )

    def _show_history_dialog(self, hist, target_price: float | None = None) -> None:
        summary = hist.windows[-1] if getattr(hist, "windows", None) else None
        HistoryDetailDialog(
            self.winfo_toplevel(),
            query=hist.query,
            points=hist.offers,
            summary=summary,
            cheapest=getattr(hist, "cheapest", ()) or (),
            target_price=target_price,
            on_create_alert=lambda q=hist.query, p=self._min30: self._open_new_alert_modal(q, p),
            on_record_price=(
                (lambda q=hist.query: self.on_record_price(q))
                if self.on_record_price is not None
                else None
            ),
        )

    def _open_offer_alert_dialog(self, offer) -> None:
        self._open_new_alert_modal(
            getattr(offer, "title", "") or self._query,
            getattr(offer, "price", None),
        )

    def _open_new_alert_modal(self, query: str, price: float | None) -> None:
        price_str = f"{price:.2f}".replace(".", ",") if price is not None else ""
        NewAlertDialog(
            self.winfo_toplevel(),
            initial_query=query,
            initial_price=price_str,
            on_submit=self._submit_modal_alert,
        )

    def _submit_modal_alert(self, query: str, max_price: float) -> None:
        add_fn = getattr(self.backend, "add_alert", None) or getattr(
            self.backend, "create_alert", None
        )
        if callable(add_fn):
            self.dispatcher.run_async(
                lambda: add_fn(query, max_price),
                name="gui-modal-alert",
            )

    # ---------------------------------------------------------------- tabela
    def _sort_key(self, key: str):
        if key == "date":
            return lambda r: r.sort_ts
        if key == "price":
            return lambda r: r.sort_price
        return lambda r: getattr(r, key).lower()

    def _sort_by(self, key: str) -> None:
        cur_key, desc = self._sort
        self._sort = (key, not desc if key == cur_key else key == "date")
        self._render_rows()

    def _render_rows(self) -> None:
        key, desc = self._sort
        rows = sorted(self._rows, key=self._sort_key(key), reverse=desc)
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(rows):
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(r.date, r.price, r.title, r.group, r.link),
            )
        self._view = rows
        for k, label, *_ in COLUMNS:
            arrow = (" ▼" if desc else " ▲") if k == key else ""
            self.tree.heading(k, text=label + arrow)

    def _selected_row(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return self._view[int(sel[0])]
        except (AttributeError, IndexError, ValueError):
            return None

    def _open_link(self, _e=None) -> None:
        row = self._selected_row()
        if row and row.link:
            webbrowser.open(row.link)

    def _copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)

    def _copy_link(self) -> None:
        row = self._selected_row()
        if row and row.link:
            self._copy(row.link)

    def _copy_title(self) -> None:
        row = self._selected_row()
        if row:
            self._copy(row.title)

    def _context_menu(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        row = self._selected_row()
        state = "normal" if row and row.link else "disabled"
        self.menu.entryconfigure(0, state=state)
        self.menu.entryconfigure(1, state=state)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _create_alert(self) -> None:
        self.on_create_alert(self._query or self.entry.get().strip(), self._min30)

    def refresh_theme(self) -> None:
        self._cards_canvas.configure(bg=theme.mode_color(theme.BG_APP))
        self.suggest_popup.apply_theme()
        self.chart.refresh_theme()
