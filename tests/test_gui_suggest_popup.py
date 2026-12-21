"""Funções puras da lista de sugestões (gui/suggest_popup.py)."""
import pytest

from monitor.gui import suggest_popup as sp


@pytest.mark.parametrize("delta,rest,expected", [
    (120, 0, (-3, 0)),        # roda para cima -> sobe
    (-120, 0, (3, 0)),
    (240, 0, (-6, 0)),
    (40, 0, (0, 40)),         # mouse de alta resolução: acumula
    (40, 80, (-3, 0)),
    (-60, 0, (0, -60)),
    (-60, -60, (3, 0)),
    (0, 0, (0, 0)),
])
def test_wheel_steps(delta, rest, expected):
    assert sp.wheel_steps(delta, rest) == expected


@pytest.mark.parametrize("cur,delta,size,expected", [
    (None, 1, 5, 0), (None, -1, 5, 4), (0, 1, 5, 1), (4, 1, 5, 4), (0, -1, 5, 0),
    (2, 9, 50, 11), (45, 9, 50, 49), (5, -9, 50, 0), (None, 1, 0, None),
])
def test_move_index(cur, delta, size, expected):
    assert sp.move_index(cur, delta, size) == expected


def measure(text):
    return len(text) * 10


def test_ellipsize_fits_and_cuts():
    assert sp.ellipsize("Air  Fryer\n Mondial", 500, measure) == ("Air Fryer Mondial", False)
    text, cut = sp.ellipsize("Air Fryer Mondial Family 4L Preta", 100, measure)
    assert cut and text.endswith("…") and measure(text) <= 100
    assert text == "Air Fryer…"  # espaço antes das reticências é removido
    assert sp.ellipsize("abc", 0, measure) == ("abc", False)


def test_count_label():
    assert sp.count_label(1) == "1 produto"
    assert sp.count_label(23) == "23 produtos"
    assert sp.count_label(50, limit=50).startswith("50+ produtos")
