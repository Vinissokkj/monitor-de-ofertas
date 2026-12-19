import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import db  # noqa: E402
from history import md_safe, price_history  # noqa: E402
from text_utils import normalize  # noqa: E402

NOW = datetime(2026, 11, 15, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db._conn = None
    yield
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def add(title: str, price: float, ago: timedelta, chat: str = "Promobit", msg_id: int = 0,
        link: str | None = "https://x.com/o") -> None:
    add.counter = getattr(add, "counter", 0) + 1
    db.insert_offer(1, chat, msg_id or add.counter, NOW - ago, title, normalize(title),
                    price, link, title)


def test_not_found_message():
    out = price_history("geladeira brastemp", now=NOW)
    assert "Nenhuma oferta encontrada" in out
    assert "Dica" in out


def test_empty_query():
    assert "Informe o nome" in price_history("  !!  ", now=NOW)


def test_windows_and_top():
    add("Air Fryer Mondial 4L", 300.0, timedelta(hours=2), chat="Pelando")
    add("Air Fryer Mondial 4L", 250.0, timedelta(days=3), chat="Ofertas BR")
    add("Fritadeira Air Fryer Philips", 450.0, timedelta(days=20))
    add("Air Fryer velha", 100.0, timedelta(days=40))  # fora da janela de 30 dias
    add("Liquidificador", 90.0, timedelta(hours=1))      # não casa com a busca

    out = price_history("air fryer", now=NOW)

    assert "Últimas 24h:** 1 oferta" in out
    assert "Últimos 7 dias:** 2 ofertas" in out
    assert "Últimos 30 dias:** 3 ofertas" in out
    assert "Menor: R$ 250,00 (Ofertas BR, 12/11 12:00)" in out  # horário de Brasília
    assert "Média: R$ 333,33" in out
    assert "Maior: R$ 450,00" in out
    assert "Último visto: R$ 300,00 (Pelando, 15/11 10:00)" in out
    assert "R$ 100,00" not in out
    assert "Liquidificador" not in out
    top = out.split("Top 3 mais baratas")[1]
    assert top.index("250,00") < top.index("300,00") < top.index("450,00")


def test_window_without_offers():
    add("Monitor LG 27", 999.0, timedelta(days=10))
    out = price_history("monitor", now=NOW)
    assert "Últimas 24h:** nenhuma oferta" in out
    assert "Últimos 30 dias:** 1 oferta" in out


def test_top_limited_to_five_and_title_truncated():
    long_title = "Notebook " + "SuperModelo " * 10
    for i in range(7):
        add(long_title, 1000.0 + i, timedelta(days=i + 1))
    out = price_history("notebook", now=NOW)
    assert "Top 5 mais baratas" in out
    assert "1.006,00" not in out.split("Top 5")[1]
    assert "…" in out


def test_markdown_in_titles_is_neutralized():
    add("Fone **JBL** __Tune__ [promo]", 199.0, timedelta(hours=1), chat="Canal `x`")
    out = price_history("fone jbl", now=NOW)
    body = out.split("\n", 1)[1]  # ignora o cabeçalho, que usa negrito de propósito
    assert "__" not in body and "`" not in body and "[" not in body
    assert md_safe("a**b") == "a*b"
