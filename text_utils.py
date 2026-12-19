"""Normalização de texto compartilhada (busca de produtos e alertas)."""
import re
import unicodedata


class _DropCombining(dict):
    """Tabela para str.translate que remove marcas combinantes (acentos após NFKD).
    Preenchida sob demanda: cada caractere é classificado uma única vez."""

    def __missing__(self, code: int):
        value = None if unicodedata.combining(chr(code)) else code
        self[code] = value
        return value


_DROP_COMBINING = _DropCombining()
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize(text: str) -> str:
    """minúsculo, sem acentos, só [a-z0-9 ], espaços colapsados."""
    if not text.isascii():
        text = unicodedata.normalize("NFKD", text).translate(_DROP_COMBINING)
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip()


def terms(query: str) -> list[str]:
    """Termos normalizados de uma busca (todos devem aparecer no título)."""
    return [t for t in normalize(query).split() if t]


# Sequências que o parser markdown do Telethon (parse_mode='md') interpretaria.
_MD_REPLACEMENTS = (("**", "*"), ("__", "_"), ("~~", "~"), ("||", "|"), ("`", "'"),
                    ("[", "("), ("]", ")"))


def md_safe(text: str) -> str:
    """Neutraliza marcações markdown em texto vindo de usuários/grupos."""
    text = text or ""
    for old, new in _MD_REPLACEMENTS:
        while old in text:
            text = text.replace(old, new)
    return text


def fmt_brl(value: float) -> str:
    s = f"{value:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")
