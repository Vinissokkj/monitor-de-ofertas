import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import alerts
import config
import db
import notifier
from text_utils import normalize


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db._conn = None
    sent: list[str] = []

    async def fake_send(text):
        sent.append(text)
        return True

    monkeypatch.setattr(notifier, "send_notification", fake_send)
    yield sent
    if db._conn is not None:
        db._conn.close()
    db._conn = None


def run(coro):
    return asyncio.run(coro)


def add_offer(title, price, msg_id=1, link="https://loja.com/p", hours_ago=1, raw=None,
              chat_id=-100):
    return db.insert_offer(
        chat_id=chat_id, chat_title="Promos BR", message_id=msg_id,
        posted_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        title=title, title_norm=normalize(title), price=price, link=link,
        raw_text=raw if raw is not None else f"🔥 {title}\nPor {price}\n{link}",
    )


# ---------------------------------------------------------------- preço
@pytest.mark.parametrize("token,expected", [
    ("3500", 3500.0),
    ("3.500", 3500.0),
    ("3500,00", 3500.0),
    ("3.499,90", 3499.9),
    ("R$3.499,90", 3499.9),
    ("299,90", 299.9),
    ("299.90", 299.9),
    ("1.299.000", 1299000.0),
    ("abc", None),
    ("128gb", None),
    ("0", None),
])
def test_parse_price(token, expected):
    assert alerts.parse_price(token) == expected


@pytest.mark.parametrize("args,query,price", [
    ("iphone 15 128gb 3500", "iphone 15 128gb", 3500.0),
    ("air fryer mondial R$ 299,90", "air fryer mondial", 299.9),
    ("iphone 15 R$ 3.499,90", "iphone 15", 3499.9),
    ("notebook dell 3.500", "notebook dell", 3500.0),
    ("tv 50 polegadas 2500,00", "tv 50 polegadas", 2500.0),
    ("ps5 por 3000", "ps5", 3000.0),
])
def test_split_query_price(args, query, price):
    assert alerts.split_query_price(args) == (query, price)


@pytest.mark.parametrize("args", ["", "3500", "iphone", "R$ 3500", "iphone caro"])
def test_split_query_price_invalid(args):
    assert alerts.split_query_price(args) is None


# ---------------------------------------------------------------- match
def test_matches():
    assert alerts.matches("iphone 15 128gb", "Apple iPhone 15 128GB Preto")
    assert alerts.matches("iphone 15 128gb", "iPhone 15 (128 GB) - Azul")
    assert alerts.matches("iphone 15 128 gb", "iPhone 15 128GB")
    assert alerts.matches("air fryer mondial", "Fritadeira Air Fryer Mondial 4L")
    assert alerts.matches("cafe", "Café Pilão 500g")
    assert not alerts.matches("iphone 15", "iPhone 14 128GB")
    assert not alerts.matches("pro", "Produto qualquer")       # palavra inteira
    assert not alerts.matches("iphone 15 pro", "iPhone 15 128GB")


def test_matches_raw_text_fallback():
    raw = "🔥 Apple iPhone 15 128GB\nSó hoje!"
    assert alerts.matches("iphone 15", "Oferta imperdível", raw)
    assert not alerts.matches("iphone 15", "Oferta", "x" * 400 + " iphone 15")


# ---------------------------------------------------------------- comandos
def test_not_alert_command(env):
    assert run(alerts.handle_command("/buscar iphone")) is None
    assert run(alerts.handle_command("olá")) is None
    assert "/alerta" in alerts.HELP_TEXT and "/testealerta" in alerts.HELP_TEXT


def test_create_alert_and_list(env):
    reply = run(alerts.handle_command("/alerta iphone 15 128gb R$ 3.499,90"))
    assert "Alerta #1" in reply and "R$ 3.499,90" in reply
    a = db.list_alerts()[0]
    assert a.query == "iphone 15 128gb" and a.target_price == 3499.9
    assert db.get_alert_query_norm(a.id) == "iphone 15 128gb"

    lst = run(alerts.handle_command("/alertas"))
    assert "#1" in lst and "iphone 15 128gb" in lst and "R$ 3.499,90" in lst


def test_create_alert_bad_format(env):
    assert "Formato" in run(alerts.handle_command("/alerta iphone"))
    assert db.list_alerts() == []


def test_alertas_empty(env):
    assert "Nenhum alerta" in run(alerts.handle_command("/alertas"))


def test_create_alert_mentions_existing_offers(env):
    add_offer("Apple iPhone 15 128GB", 3299.0, msg_id=1)
    add_offer("Apple iPhone 15 128GB", 3999.0, msg_id=2)          # acima do alvo
    add_offer("Apple iPhone 15 128GB", 3100.0, msg_id=3, hours_ago=48)  # antigo
    add_offer("iPhone 14 128GB", 2500.0, msg_id=4)                # outro produto
    reply = run(alerts.handle_command("/alerta iphone 15 3500"))
    assert "1 oferta" in reply and "R$ 3.299,00" in reply
    assert "R$ 3.999,00" not in reply and "R$ 3.100,00" not in reply
    assert "R$ 2.500,00" not in reply
    assert env == []  # não envia WhatsApp para ofertas já existentes


def test_remover(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    assert "removido" in run(alerts.handle_command("/remover 1"))
    assert db.list_alerts() == []
    assert "não encontrado" in run(alerts.handle_command("/remover 1"))
    assert "não encontrado" in run(alerts.handle_command("/remover 99"))
    assert "Formato" in run(alerts.handle_command("/remover abc"))


def test_command_with_bot_suffix(env):
    assert "Alerta #1" in run(alerts.handle_command("/alerta@MeuBot ps5 3000"))


def test_testewhats(env, monkeypatch):
    assert "enviada" in run(alerts.handle_command("/testewhats"))
    assert len(env) == 1

    async def fail(text):
        return False
    monkeypatch.setattr(notifier, "send_notification", fail)
    assert "Falha" in run(alerts.handle_command("/testewhats"))


# ---------------------------------------------------------------- check_offer
def test_check_offer_sends_and_dedups(env):
    run(alerts.handle_command("/alerta iphone 15 128gb 3500"))
    raw = "🔥 Apple iPhone 15 128GB Preto\nDe R$ 4.999 por R$ 3.299\nhttps://loja.com/x"
    oid = add_offer("Apple iPhone 15 128GB Preto", 3299.0, msg_id=10, raw=raw)

    run(alerts.check_offer(oid, "Apple iPhone 15 128GB Preto", 3299.0,
                           "https://loja.com/x", "Promos BR", raw))
    assert len(env) == 1
    msg = env[0]
    assert msg.startswith("🔔 Alerta de preço: iphone 15 128gb")
    assert "R$ 3.299,00" in msg and "R$ 3.500,00" in msg
    assert "Promos BR" in msg and "https://loja.com/x" in msg
    assert "Mensagem original" in msg and "De R$ 4.999 por R$ 3.299" in msg

    # mesma oferta de novo -> não reenvia
    run(alerts.check_offer(oid, "Apple iPhone 15 128GB Preto", 3299.0,
                           "https://loja.com/x", "Promos BR", raw))
    assert len(env) == 1


def test_check_offer_above_target_no_send(env):
    run(alerts.handle_command("/alerta iphone 15 3500"))
    oid = add_offer("Apple iPhone 15 128GB", 3600.0, msg_id=11)
    run(alerts.check_offer(oid, "Apple iPhone 15 128GB", 3600.0, None, "Promos BR", "iphone"))
    assert env == []


def test_check_offer_equal_target_sends(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    oid = add_offer("Console PS5 Slim", 3000.0, msg_id=12)
    run(alerts.check_offer(oid, "Console PS5 Slim", 3000.0, None, "G", ""))
    assert len(env) == 1


def test_check_offer_no_match(env):
    run(alerts.handle_command("/alerta iphone 15 3500"))
    oid = add_offer("Samsung Galaxy S24", 3000.0, msg_id=13)
    run(alerts.check_offer(oid, "Samsung Galaxy S24", 3000.0, None, "G", "Galaxy S24"))
    assert env == []


def test_check_offer_removed_alert_no_send(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    run(alerts.handle_command("/remover 1"))
    oid = add_offer("Console PS5", 2500.0, msg_id=14)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))
    assert env == []


def test_check_offer_multiple_alerts(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    run(alerts.handle_command("/alerta ps5 slim 2800"))
    oid = add_offer("Console PS5 Slim", 2700.0, msg_id=15)
    run(alerts.check_offer(oid, "Console PS5 Slim", 2700.0, None, "G", ""))
    assert len(env) == 2


def test_check_offer_long_raw_text_trimmed(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    raw = "PS5 " + "texto muito longo " * 400  # > limite de qualquer backend
    oid = add_offer("Console PS5", 2500.0, msg_id=16, raw=raw)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, "https://x.y", "G", raw))
    assert len(env) == 1 and len(env[0]) <= notifier.max_len()
    assert env[0].endswith("…")


def test_check_offer_never_raises(env, monkeypatch):
    run(alerts.handle_command("/alerta ps5 3000"))

    async def boom(text):
        raise RuntimeError("falhou")
    monkeypatch.setattr(notifier, "send_notification", boom)
    oid = add_offer("Console PS5", 2500.0, msg_id=17)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))  # não levanta


# ---------------------------------------------------------------- query_norm no Alert
def test_alert_dataclass_has_query_norm(env):
    run(alerts.handle_command("/alerta Café Pilão 20"))
    assert db.list_alerts()[0].query_norm == "cafe pilao"


# ---------------------------------------------------------------- falha de envio (fix 1)
def test_failed_send_removes_hit_and_allows_retry(env, monkeypatch):
    run(alerts.handle_command("/alerta ps5 3000"))
    oid = add_offer("Console PS5", 2500.0, msg_id=20)

    async def fail(text):
        return False
    monkeypatch.setattr(notifier, "send_notification", fail)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))
    # hit desfeito: pode registrar de novo
    assert db.get_conn().execute("SELECT COUNT(*) FROM alert_hits").fetchone()[0] == 0

    sent = []

    async def ok(text):
        sent.append(text)
        return True
    monkeypatch.setattr(notifier, "send_notification", ok)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))
    assert len(sent) == 1
    assert db.get_conn().execute("SELECT COUNT(*) FROM alert_hits").fetchone()[0] == 1


def test_send_exception_removes_hit(env, monkeypatch):
    run(alerts.handle_command("/alerta ps5 3000"))
    oid = add_offer("Console PS5", 2500.0, msg_id=21)

    async def boom(text):
        raise RuntimeError("falhou")
    monkeypatch.setattr(notifier, "send_notification", boom)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))
    assert db.record_alert_hit(1, oid) is True  # não ficou registrado


def test_delete_alert_hit(env):
    db.get_conn()
    assert db.record_alert_hit(1, 1) is True
    db.delete_alert_hit(1, 1)
    assert db.record_alert_hit(1, 1) is True


# ---------------------------------------------------------------- dedup (fix 6)
def test_same_message_same_price_different_titles_both_stored(env):
    a = add_offer("Fone JBL Tune 520", 199.0, msg_id=30)
    b = add_offer("Fone JBL Tune 720", 199.0, msg_id=30)
    assert a is not None and b is not None and a != b
    assert add_offer("Fone JBL Tune 520", 199.0, msg_id=30) is None  # duplicata exata


def test_repost_in_other_group_not_resent(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    o1 = add_offer("Console PS5 Slim", 2500.0, msg_id=40, chat_id=-100)
    o2 = add_offer("Console PS5 Slim", 2500.0, msg_id=77, chat_id=-200)
    run(alerts.check_offer(o1, "Console PS5 Slim", 2500.0, None, "Grupo A", ""))
    run(alerts.check_offer(o2, "Console PS5 Slim", 2500.0, None, "Grupo B", ""))
    assert len(env) == 1

    # preço diferente -> é outra promoção, envia
    o3 = add_offer("Console PS5 Slim", 2400.0, msg_id=78, chat_id=-200)
    run(alerts.check_offer(o3, "Console PS5 Slim", 2400.0, None, "Grupo B", ""))
    assert len(env) == 2


def test_repost_after_window_is_sent(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    o1 = add_offer("Console PS5 Slim", 2500.0, msg_id=41, chat_id=-100)
    run(alerts.check_offer(o1, "Console PS5 Slim", 2500.0, None, "Grupo A", ""))
    old = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    db.get_conn().execute("UPDATE alert_hits SET sent_at = ?", (old,))
    db.get_conn().commit()
    o2 = add_offer("Console PS5 Slim", 2500.0, msg_id=79, chat_id=-200)
    run(alerts.check_offer(o2, "Console PS5 Slim", 2500.0, None, "Grupo B", ""))
    assert len(env) == 2


def test_recent_hit_exists_per_alert(env):
    run(alerts.handle_command("/alerta ps5 3000"))
    oid = add_offer("Console PS5", 2500.0, msg_id=42)
    since = datetime.now(timezone.utc) - timedelta(hours=12)
    assert not db.recent_hit_exists(1, normalize("Console PS5"), 2500.0, since)
    db.record_alert_hit(1, oid)
    assert db.recent_hit_exists(1, normalize("Console PS5"), 2500.0, since)
    assert not db.recent_hit_exists(2, normalize("Console PS5"), 2500.0, since)
    assert not db.recent_hit_exists(1, normalize("Console PS5"), 2499.0, since)


# ---------------------------------------------------------------- markdown (fix 3)
def test_alert_replies_are_markdown_safe(env):
    reply = run(alerts.handle_command("/alerta fone __jbl__ 300"))
    assert "__" not in reply
    db.insert_offer(chat_id=-1, chat_title="Canal `x` **top**", message_id=50,
                    posted_at=datetime.now(timezone.utc), title="Fone [JBL] **promo**",
                    title_norm=normalize("Fone [JBL] **promo**"), price=199.0,
                    link="https://loja.com/a__b", raw_text="Fone JBL")
    reply = run(alerts.handle_command("/alerta fone jbl 300"))
    body = reply.replace("https://loja.com/a__b", "")
    assert "**" not in body and "`" not in body and "[" not in body
    assert "\n  https://loja.com/a__b" in reply  # URL crua em linha própria
    assert "__" not in run(alerts.handle_command("/alertas"))


# ---------------------------------------------------------------- banco fora do event loop
def _track_loop_usage(monkeypatch, names):
    seen = []
    for name in names:
        real = getattr(db, name)

        def wrap(*a, _real=real, _name=name, **k):
            try:
                asyncio.get_running_loop()
                on_loop = True
            except RuntimeError:
                on_loop = False
            seen.append((_name, on_loop))
            return _real(*a, **k)
        monkeypatch.setattr(db, name, wrap)
    return seen


def test_db_calls_run_off_the_event_loop(env, monkeypatch):
    seen = _track_loop_usage(monkeypatch, ["add_alert", "search_offers", "list_alerts",
                                           "claim_alert_hit", "deactivate_alert",
                                           "delete_alert_hit"])
    run(alerts.handle_command("/alerta ps5 3000"))
    run(alerts.handle_command("/alertas"))
    oid = add_offer("Console PS5", 2500.0, msg_id=90)

    async def fail(text):
        return False
    monkeypatch.setattr(notifier, "send_notification", fail)
    run(alerts.check_offer(oid, "Console PS5", 2500.0, None, "G", ""))
    run(alerts.handle_command("/remover 1"))
    names = {n for n, _ in seen}
    assert names == {"add_alert", "search_offers", "list_alerts", "claim_alert_hit",
                     "deactivate_alert", "delete_alert_hit"}
    assert not [n for n, on_loop in seen if on_loop], seen
