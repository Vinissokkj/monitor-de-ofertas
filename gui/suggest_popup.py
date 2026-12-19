"""Lista de sugestões (autocompletar) com rolagem, abaixo do campo de busca.

- até SUGGEST_LIMIT títulos, ~VISIBLE_ROWS linhas visíveis, barra de rolagem;
- roda do mouse rola a lista (e não a página atrás) enquanto o ponteiro está sobre ela;
- teclado (controlado pela aba Buscar): ↑/↓, PgUp/PgDn, Enter, Esc;
- títulos longos terminam com "…" e mostram o título completo num tooltip ao parar o mouse;
- cabeçalho com a contagem ("23 produtos"); cores seguem o tema claro/escuro.

As partes puras (passos da roda, mover seleção, reticências, rótulo) ficam em funções
testáveis sem Tk.
"""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Sequence

import customtkinter as ctk

from gui import theme

SUGGEST_LIMIT = 50
VISIBLE_ROWS = 10
WHEEL_DELTA = 120          # Windows: um "dente" da roda = 120
LINES_PER_NOTCH = 3
TOOLTIP_DELAY_MS = 450
ELLIPSIS = "…"

POPUP_COLORS = {
    "light": {"bg": "#ffffff", "fg": "#111827", "muted": "#64748b", "border": "#cbd5e1",
              "sel_bg": "#dbeafe", "sel_fg": "#111827", "tip_bg": "#111827",
              "tip_fg": "#f9fafb"},
    "dark": {"bg": "#1c212b", "fg": "#f3f4f6", "muted": "#9aa3b2", "border": "#3a4150",
             "sel_bg": "#273c1d", "sel_fg": "#d9f99d", "tip_bg": "#0e1116",
             "tip_fg": "#f3f4f6"},
}


# ------------------------------------------------------------------ funções puras
def wheel_steps(delta: int, remainder: int = 0) -> tuple[int, int]:
    """Converte o `event.delta` da roda (Windows: ±120 por dente; mouses de alta resolução
    mandam frações) em linhas para `yview_scroll`. Retorna (linhas, resto acumulado).
    Roda para cima (delta > 0) = rolar para cima (linhas negativas)."""
    total = remainder + int(delta)
    notches = int(total / WHEEL_DELTA)          # trunca em direção ao zero
    rest = total - notches * WHEEL_DELTA
    return -notches * LINES_PER_NOTCH, rest


def move_index(current: int | None, delta: int, size: int) -> int | None:
    """Nova seleção após mover `delta` linhas (presa entre 0 e size-1)."""
    if size <= 0:
        return None
    if current is None:
        return 0 if delta > 0 else size - 1
    return max(0, min(size - 1, current + delta))


def ellipsize(text: str, max_px: int, measure: Callable[[str], int]) -> tuple[str, bool]:
    """Corta `text` com '…' para caber em `max_px`. Retorna (texto, foi_cortado)."""
    clean = " ".join((text or "").split())
    if max_px <= 0 or measure(clean) <= max_px:
        return clean, False
    lo, hi = 0, len(clean)
    while lo < hi:  # maior prefixo que cabe com as reticências
        mid = (lo + hi + 1) // 2
        if measure(clean[:mid].rstrip() + ELLIPSIS) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return clean[:lo].rstrip() + ELLIPSIS, True


def count_label(n: int, limit: int = SUGGEST_LIMIT) -> str:
    noun = "produto" if n == 1 else "produtos"
    if n >= limit:
        return f"{n}+ {noun} · digite mais para refinar"
    return f"{n} {noun}"


# ------------------------------------------------------------------ widget
class SuggestPopup(tk.Frame):
    """Lista suspensa posicionada (place) dentro de `host`, logo abaixo de `entry`."""

    def __init__(self, host, entry, on_pick: Callable[[str], None]):
        super().__init__(host, bd=0, highlightthickness=1)
        self.host = host
        self.entry = entry
        self.on_pick = on_pick
        self.items: list[str] = []
        self._truncated: list[bool] = []
        self._visible = False
        self._wheel_rest = 0
        self._tip: tk.Toplevel | None = None
        self._tip_label: tk.Label | None = None
        self._tip_after: str | None = None
        self._tip_index: int | None = None
        self._font = tkfont.Font(family=theme.FONT_FAMILY, size=11)
        self._small = tkfont.Font(family=theme.FONT_FAMILY, size=9)

        head = tk.Frame(self, bd=0)
        head.pack(side="top", fill="x")
        self.count_lbl = tk.Label(head, anchor="w", font=self._small, padx=10, pady=4)
        self.count_lbl.pack(side="left")
        self.hint_lbl = tk.Label(head, anchor="e", font=self._small, padx=10, pady=4,
                                 text="↑↓ navegar · Enter buscar · Esc fechar")
        self.hint_lbl.pack(side="right")
        self.sep = tk.Frame(self, height=1, bd=0)
        self.sep.pack(side="top", fill="x")

        body = tk.Frame(self, bd=0)
        body.pack(side="top", fill="both", expand=True)
        self.listbox = tk.Listbox(
            body, activestyle="none", takefocus=0, font=self._font, borderwidth=0,
            highlightthickness=0, relief="flat", height=VISIBLE_ROWS, exportselection=False,
        )
        self.listbox.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        self.scrollbar = ctk.CTkScrollbar(body, command=self.listbox.yview, width=12,
                                          corner_radius=6)
        self.listbox.configure(yscrollcommand=self.scrollbar.set)
        self._head, self._body = head, body

        lb = self.listbox
        lb.bind("<Button-1>", self._on_click)
        lb.bind("<Double-Button-1>", lambda _e: "break")
        lb.bind("<B1-Motion>", lambda _e: "break")
        lb.bind("<Motion>", self._on_motion)
        lb.bind("<Leave>", lambda _e: self._cancel_tip())
        self._bind_wheel(self)

        top = host.winfo_toplevel()
        top.bind("<Button-1>", self._on_global_click, add="+")
        top.bind("<Unmap>", lambda e: self.hide() if e.widget is top else None, add="+")
        entry.bind("<Configure>", lambda _e: self.reposition(), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    # ---------------------------------------------------------------- estado
    @property
    def visible(self) -> bool:
        return self._visible

    def selected_index(self) -> int | None:
        sel = self.listbox.curselection()
        return int(sel[0]) if sel else None

    def selected_title(self) -> str | None:
        i = self.selected_index()
        return self.items[i] if i is not None and i < len(self.items) else None

    def contains(self, widget) -> bool:
        path = str(widget)
        me = str(self)
        return path == me or path.startswith(me + ".")

    # ---------------------------------------------------------------- mostrar/ocultar
    def show(self, items: Sequence[str]) -> None:
        self.items = [" ".join(i.split()) for i in items if i and i.strip()]
        if not self.items:
            self.hide()
            return
        self.apply_theme()
        self.count_lbl.configure(text=count_label(len(self.items)))
        self._wheel_rest = 0
        self._cancel_tip()
        self._fill()
        self.listbox.selection_clear(0, "end")
        self.listbox.yview_moveto(0)
        self._visible = True
        self.reposition()
        self.lift()

    def hide(self) -> None:
        self._cancel_tip()
        if self._visible:
            self.place_forget()
            self._visible = False

    def _text_width(self) -> int:
        width = max(self.entry.winfo_width(), 200)
        scroll = 16 if len(self.items) > VISIBLE_ROWS else 0
        return width - scroll - 2 - 4 - 10   # borda, padx, folga interna do Listbox

    def _fill(self) -> None:
        max_px = self._text_width()
        self.listbox.delete(0, "end")
        self._truncated = []
        for title in self.items:
            text, cut = ellipsize(title, max_px, self._font.measure)
            self.listbox.insert("end", " " + text)
            self._truncated.append(cut)

    def reposition(self) -> None:
        if not self._visible:
            return
        try:
            x = self.entry.winfo_rootx() - self.host.winfo_rootx()
            y = (self.entry.winfo_rooty() - self.host.winfo_rooty()
                 + self.entry.winfo_height() + 2)
            width = self.entry.winfo_width()
            # cabe na área disponível abaixo do campo (janela pequena -> menos linhas)
            line = self._font.metrics("linespace") + 1
            head_h = self._small.metrics("linespace") + 10
            avail = self.host.winfo_height() - y - 8
            fit = max(3, (avail - head_h - 12) // max(line, 1))
            rows = max(1, min(len(self.items), VISIBLE_ROWS, fit))
            self.listbox.configure(height=rows)
            if len(self.items) > rows:
                self.scrollbar.pack(side="right", fill="y", padx=(2, 3), pady=4)
            else:
                self.scrollbar.pack_forget()
            if width > 1 and self._truncated and self.listbox.size() == len(self.items):
                sel = self.selected_index()
                top = self.listbox.nearest(0)
                self._fill()
                if sel is not None:
                    self.listbox.selection_set(sel)
                self.listbox.yview(top)
            self.place(x=x, y=y, width=width)
            self.lift()
        except tk.TclError:
            pass

    def apply_theme(self) -> None:
        c = POPUP_COLORS["dark" if theme.is_dark() else "light"]
        self.configure(bg=c["bg"], highlightbackground=c["border"], highlightcolor=c["border"])
        for w in (self._head, self._body):
            w.configure(bg=c["bg"])
        self.sep.configure(bg=c["border"])
        self.count_lbl.configure(bg=c["bg"], fg=c["muted"])
        self.hint_lbl.configure(bg=c["bg"], fg=c["muted"])
        self.listbox.configure(bg=c["bg"], fg=c["fg"], selectbackground=c["sel_bg"],
                               selectforeground=c["sel_fg"])
        self.scrollbar.configure(fg_color=c["bg"])

    # ---------------------------------------------------------------- seleção
    def move(self, delta: int) -> None:
        idx = move_index(self.selected_index(), delta, len(self.items))
        if idx is None:
            return
        self._select(idx)

    def page(self, direction: int) -> None:
        rows = int(self.listbox.cget("height")) or VISIBLE_ROWS
        self.move(direction * max(rows - 1, 1))

    def _select(self, idx: int, see: bool = True) -> None:
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(idx)
        self.listbox.activate(idx)
        if see:
            self.listbox.see(idx)

    def pick(self, idx: int | None = None) -> None:
        if idx is None:
            idx = self.selected_index()
        if idx is None or idx >= len(self.items):
            return
        title = self.items[idx]
        self.hide()
        self.on_pick(title)

    # ---------------------------------------------------------------- mouse
    def _bind_wheel(self, widget) -> None:
        # tk.Misc.bind direto: os widgets CTk recusam bind sem add="+", e aqui queremos
        # substituir a rolagem própria do CTkScrollbar pela da lista.
        tk.Misc.bind(widget, "<MouseWheel>", self._on_wheel)
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _on_wheel(self, event) -> str:
        lines, self._wheel_rest = wheel_steps(getattr(event, "delta", 0), self._wheel_rest)
        if lines:
            self._cancel_tip()
            self.listbox.yview_scroll(lines, "units")
        return "break"  # não deixa a página atrás (bind_all dos cards) rolar

    def _on_click(self, event) -> str:
        if self.items:
            self.pick(self.listbox.nearest(event.y))
        return "break"  # sem a seleção/foco padrão do Listbox: o foco fica no campo

    def _on_motion(self, event) -> None:
        if not self.items:
            return
        idx = self.listbox.nearest(event.y)
        if idx != self.selected_index():
            self._select(idx, see=False)
        if idx != self._tip_index:
            self._cancel_tip()
            self._tip_index = idx
            if idx < len(self._truncated) and self._truncated[idx]:
                self._tip_after = self.after(
                    TOOLTIP_DELAY_MS,
                    lambda i=idx, x=event.x_root, y=event.y_root: self._show_tip(i, x, y))

    def _on_global_click(self, event) -> None:
        if not self._visible:
            return
        w = event.widget
        if self.contains(w):
            return
        if str(w) == str(self.entry) or str(w).startswith(str(self.entry) + "."):
            return
        self.hide()

    # ---------------------------------------------------------------- tooltip do título
    def _show_tip(self, idx: int, x_root: int, y_root: int) -> None:
        self._tip_after = None
        if not self._visible or idx >= len(self.items):
            return
        c = POPUP_COLORS["dark" if theme.is_dark() else "light"]
        if self._tip is None or not self._tip.winfo_exists():
            self._tip = tk.Toplevel(self)
            self._tip.wm_overrideredirect(True)
            try:
                self._tip.attributes("-topmost", True)
            except tk.TclError:
                pass
            self._tip_label = tk.Label(self._tip, justify="left", font=self._small,
                                       padx=8, pady=4, bd=0, wraplength=520)
            self._tip_label.pack()
        self._tip.configure(bg=c["tip_bg"])
        self._tip_label.configure(text=self.items[idx], bg=c["tip_bg"], fg=c["tip_fg"])
        self._tip.wm_geometry(f"+{x_root + 14}+{y_root + 18}")
        self._tip.deiconify()
        self._tip.lift()

    def _cancel_tip(self) -> None:
        self._tip_index = None
        if self._tip_after is not None:
            try:
                self.after_cancel(self._tip_after)
            except tk.TclError:
                pass
            self._tip_after = None
        if self._tip is not None:
            try:
                self._tip.withdraw()
            except tk.TclError:
                self._tip = None

    def _on_destroy(self, event) -> None:
        if event.widget is not self:
            return
        self._cancel_tip()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None
