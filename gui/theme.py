"""Cores, fontes e utilidades visuais compartilhadas."""
from __future__ import annotations

import sys
from pathlib import Path
from tkinter import ttk

import customtkinter as ctk

APP_TITLE = "Monitor de Ofertas"
RADAR_TITLE = "Radar de Preços"
FONT_FAMILY = "Segoe UI"
FONT_MONO = "Consolas"

# Cores no formato (claro, escuro) aceito pelo customtkinter — paleta dark-first "Radar de Preços" (v0)
BG_APP = ("#f8fafc", "#0e1116")
SURFACE = ("#f1f5f9", "#161a22")
SURFACE_ALT = ("#e2e8f0", "#1c212b")
CARD_BG = ("#ffffff", "#161a22")
CARD_HOVER = ("#f8fafc", "#1f2530")
CARD_BORDER = ("#e5e7eb", "#262b36")
CARD_BORDER_SUBTLE = ("#f1f5f9", "#1f2530")
INPUT_BORDER = ("#d1d5db", "#323846")

TEXT_PRIMARY = ("#0f172a", "#f3f4f6")
TEXT_SECONDARY = ("#475569", "#cbd5e1")
MUTED_TEXT = ("#64748b", "#9aa3b2")
TEXT_DIM = ("#94a3b8", "#6b7280")

ACCENT = ("#65a30d", "#a3e635")
PRIMARY = ACCENT
PRIMARY_FG = ("#ffffff", "#172608")
PRIMARY_HOVER = ("#4d7c0f", "#bef264")
PRICE_GOOD = ("#059669", "#a3e635")
SUCCESS = PRICE_GOOD
WARNING = ("#d97706", "#f5b841")
DANGER = ("#dc2626", "#ef5b50")

BANNER_BG = ("#fef3c7", "#2e2412")
BANNER_TEXT = ("#78350f", "#f5b841")
LINK = ("#2563eb", "#a3e635")
TABLE_BG = ("#ffffff", "#161a22")
TABLE_ALT_BG = ("#f8fafc", "#1c212b")

RADIUS_CARD = 12
RADIUS_CONTROL = 8

# Tokens de selos/badges (bg, fg)
BADGE_SUCCESS_BG = ("#d1fae5", "#1e2e16")
BADGE_SUCCESS_FG = ("#065f46", "#a3e635")
BADGE_WARNING_BG = ("#fef3c7", "#2e2412")
BADGE_WARNING_FG = ("#92400e", "#f5b841")
BADGE_DANGER_BG = ("#fee2e2", "#311c1e")
BADGE_DANGER_FG = ("#991b1b", "#ef5b50")
BADGE_INFO_BG = ("#dbeafe", "#1c2638")
BADGE_INFO_FG = ("#1e40af", "#60a5fa")
BADGE_NEUTRAL_BG = ("#f1f5f9", "#1c212b")
BADGE_NEUTRAL_FG = ("#475569", "#9aa3b2")

# Estado do monitor -> cor do selo (rótulos em helpers.STATE_LABELS)
STATE_COLORS: dict[str, str] = {
    "parado": "#6b7280",
    "conectando": "#f5b841",
    "aguardando_login": "#8b5cf6",
    "conectado": "#65a30d",
    "sincronizando": "#3b82f6",
    "erro": "#ef5b50",
}

# Paleta do gráfico por modo
CHART_COLORS = {
    "light": {
        "bg": "#ffffff",
        "fg": "#374151",
        "grid": "#e5e7eb",
        "points": "#93c5fd",
        "line": "#2563eb",
        "avg": "#9ca3af",
        "min": "#059669",
        "target": "#d97706",
        "fill": "#dbeafe",
        "guide": "#94a3b8",
        "tip_bg": "#ffffff",
        "tip_fg": "#0f172a",
        "tip_border": "#cbd5e1",
        "tip_muted": "#64748b",
    },
    "dark": {
        "bg": "#161a22",
        "fg": "#9aa3b2",
        "grid": "#262b36",
        "points": "#a3e635",
        "line": "#a3e635",
        "avg": "#9aa3b2",
        "min": "#64748b",
        "target": "#f5b841",
        "fill": "#1e2e16",
        "guide": "#6b7280",
        "tip_bg": "#1f2530",
        "tip_fg": "#f3f4f6",
        "tip_border": "#3a4150",
        "tip_muted": "#9aa3b2",
    },
}


def resource_path(relative: str) -> Path:
    """Caminho de um recurso empacotado (funciona no PyInstaller via sys._MEIPASS)."""
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parent.parent
    return root / relative


ICON_PATH = "gui/assets/icon.ico"


def is_dark() -> bool:
    return ctk.get_appearance_mode().lower() == "dark"


def mode_color(pair: str | tuple[str, str]) -> str:
    if isinstance(pair, str):
        return pair
    return pair[1] if is_dark() else pair[0]


def font(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_display(size: int = 22, weight: str = "bold") -> ctk.CTkFont:
    """Fonte de destaque para cabeçalho principal."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_kpi(size: int = 26, weight: str = "bold") -> ctk.CTkFont:
    """Fonte numérica de grande impacto para KPIs e preços."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_title(size: int = 15, weight: str = "bold") -> ctk.CTkFont:
    """Fonte para títulos de cartões e seções."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_body(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    """Fonte padrão para corpo de texto."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_caption(size: int = 11, weight: str = "normal") -> ctk.CTkFont:
    """Fonte auxiliar para metadados e legendas."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def font_mono(size: int = 12, weight: str = "normal") -> ctk.CTkFont:
    """Fonte monoespaçada para logs, timestamps e valores tabulares."""
    return ctk.CTkFont(family=FONT_MONO, size=size, weight=weight)


def style_treeview(root) -> None:
    """Ajusta o ttk.Treeview às cores do modo atual (claro/escuro)."""
    dark = is_dark()
    bg = "#161a22" if dark else "#ffffff"
    fg = "#f3f4f6" if dark else "#111827"
    head_bg = "#1c212b" if dark else "#f3f4f6"
    head_fg = "#9aa3b2" if dark else "#374151"
    sel = "#1e2e16" if dark else "#bfdbfe"
    sel_fg = "#a3e635" if dark else "#111827"
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:  # noqa: BLE001
        pass
    style.configure("Treeview", background=bg, fieldbackground=bg, foreground=fg,
                    rowheight=30, borderwidth=0, font=(FONT_FAMILY, 10),
                    bordercolor=bg, lightcolor=bg, darkcolor=bg)
    style.configure("Treeview.Heading", background=head_bg, foreground=head_fg,
                    relief="flat", font=(FONT_FAMILY, 10, "bold"),
                    bordercolor=head_bg, lightcolor=head_bg, darkcolor=head_bg)
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.map("Treeview", background=[("selected", sel)], foreground=[("selected", sel_fg)])
    style.map("Treeview.Heading", background=[("active", head_bg)])
