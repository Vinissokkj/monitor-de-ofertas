"""Janela completa com um backend falso (pulado se o Tk não puder iniciar)."""
import concurrent.futures
import gc
import time
import tkinter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ctk = pytest.importorskip("customtkinter")


def _tk_available() -> bool:
    try:
        import tkinter
        r = tkinter.Tk()
        r.destroy()
        return True
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _tk_available(), reason="Tk indisponível")


@dataclass
class Offer:
    posted_at: datetime
    price: float
    title: str = "Air Fryer Mondial 4L"
    chat_title: str = "Promos"
    link: str | None = "https://example.com/p"


@dataclass
class Window:
    label: str
    days: float
    count: int
    min_price: float | None
    avg_price: float | None
    max_price: float | None
    last_price: float | None
    min_offer: Offer | None = None
    last_offer: Offer | None = None


@dataclass
class History:
    query: str
    windows: list
    offers: list
    cheapest: list = field(default_factory=list)


@dataclass
class Alert:
    id: int
    query: str
    target_price: float
    created_at: datetime


class FakeService:
    def __init__(self, on_state, on_log, on_new_offers):
        self.on_state, self.on_log, self.on_new_offers = on_state, on_log, on_new_offers
        self.state = "parado"
        self.account_name = None
        self.started = 0
        self.stopped = 0
        self.closed = 0

    def close(self):
        self.closed += 1

    def start(self, ask_phone, ask_code, ask_password):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def send_test_notification(self):
        f = concurrent.futures.Future()
        f.set_result(True)
        return f


class FakeBackend:
    base_dir = Path(".")
    editable_keys = ["TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_BOT_TOKEN",
                     "TELEGRAM_NOTIFY_CHAT_ID", "NOTIFY_BACKEND", "BACKFILL_DAYS",
                     "WHATSAPP_PHONE", "CALLMEBOT_APIKEY", "TWILIO_ACCOUNT_SID",
                     "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM"]

    def __init__(self, configured=True):
        self.configured = configured
        self.saved = None
        self.alerts = [Alert(1, "iphone 15", 3500.0, datetime.now(timezone.utc))]
        self.service = None

    def config_values(self):
        return {k: "" for k in self.editable_keys} | {"NOTIFY_BACKEND": "telegram",
                                                     "BACKFILL_DAYS": "30"}

    def config_update(self, values):
        self.saved = values

    def is_telegram_configured(self):
        return self.configured

    def history(self, query):
        now = datetime.now(timezone.utc)
        offers = [Offer(now - timedelta(days=d, hours=1), p)
                  for d, p in [(20, 399.9), (10, 349.9), (5, 299.9), (0, 319.9)]]
        w = Window("Últimos 30 dias", 30, 4, 299.9, 342.4, 399.9, 319.9, offers[2], offers[3])
        e = Window("Últimas 24h", 1, 1, 319.9, 319.9, 319.9, 319.9, offers[3], offers[3])
        return History(query, [e, e, w], offers)

    def suggest_titles(self, prefix, limit=8):
        return ["Air Fryer Mondial 4L", "Air Fryer Philco"]

    def stats(self):
        return {"total_offers": 4, "groups": 1, "last_offer_at": datetime.now(timezone.utc)}

    def list_alerts(self):
        return list(self.alerts)

    def create_alert(self, query, price):
        self.alerts.append(Alert(len(self.alerts) + 1, query, price, datetime.now(timezone.utc)))
        return len(self.alerts)

    def deactivate_alert(self, alert_id):
        return True

    def parse_price(self, token):
        try:
            return float(token.replace(".", "").replace(",", "."))
        except ValueError:
            return None

    def create_service(self, on_state, on_log, on_new_offers):
        self.service = FakeService(on_state, on_log, on_new_offers)
        return self.service


def pump(win, until=lambda: True, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        win.update()
        if until():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def window_factory():
    from gui.app_window import AppWindow
    created = []

    def make(backend, autostart=False):
        # Criar vários interpretadores Tcl/Tk em sequência no mesmo processo falha de vez
        # em quando no Windows ("invalid command name tcl_findLibrary") — falha do Tcl ao
        # inicializar, não do app. Tenta de novo algumas vezes.
        for attempt in range(5):
            try:
                win = AppWindow(backend, autostart=autostart)
                break
            except tkinter.TclError:
                if attempt == 4:
                    raise
                gc.collect()
                time.sleep(0.2)
        created.append(win)
        pump(win, lambda: False, timeout=0.5)
        return win
    yield make
    for w in created:
        try:
            w._destroy()
        except Exception:  # noqa: BLE001
            pass


def test_search_fills_cards_table_and_alert_prefill(window_factory):
    backend = FakeBackend()
    win = window_factory(backend)
    tab = win.search_tab
    tab.set_query("air fryer")
    tab.search()
    assert pump(win, lambda: len(tab.tree.get_children()) == 4)
    assert tab.cards[2].min.cget("text") == "R$ 299,90"
    first = tab.tree.item(tab.tree.get_children()[0], "values")
    assert first[1] == "R$ 319,90"  # mais recente primeiro
    tab._sort_by("price")
    first = tab.tree.item(tab.tree.get_children()[0], "values")
    assert first[1] == "R$ 299,90"  # 1º clique em Preço: mais barato primeiro
    tab._create_alert()
    assert win.alerts_tab.query.get() == "air fryer"
    assert win.alerts_tab.price.get() == "299,90"
    assert win.tabs.get() == "Alertas"


def test_service_callbacks_marshalled_and_log_trimmed(window_factory):
    backend = FakeBackend()
    win = window_factory(backend)
    svc = backend.service
    import threading
    t = threading.Thread(target=lambda: (svc.on_state("sincronizando", "grupo 3/25"),
                                         [svc.on_log(f"l{i}") for i in range(600)]))
    t.start()
    t.join()
    assert pump(win, lambda: win.badge.cget("text") == "Sincronizando")
    assert win.detail.cget("text") == "grupo 3/25"
    assert win.connect_btn.cget("text") == "Desconectar"
    pump(win, lambda: len(win.logbuf) == 500 and win.logbuf.lines[-1] == "l599")
    assert len(win.logbuf) == 500
    assert win.log_box.get("1.0", "end").strip().splitlines()[-1] == "l599"
    assert len(win.log_box.get("1.0", "end").strip().splitlines()) == 500


def test_unconfigured_opens_settings(window_factory):
    backend = FakeBackend(configured=False)
    win = window_factory(backend, autostart=True)
    pump(win, lambda: False, timeout=0.6)
    assert win.tabs.get() == "Configurações"
    assert win.settings_tab.banner.winfo_ismapped()
    assert backend.service.started == 0


def test_autostart_when_configured(window_factory):
    backend = FakeBackend(configured=True)
    win = window_factory(backend, autostart=True)
    pump(win, lambda: backend.service.started == 1, timeout=2)
    assert backend.service.started == 1


def test_login_dialog_closed_when_service_stops(window_factory):
    backend = FakeBackend()
    win = window_factory(backend)
    answers = []
    win._on_state("erro", "Código inválido.")
    win._prompt("code", answers.append)
    pump(win, lambda: False, timeout=0.2)
    assert len(win._dialogs) == 1
    win._on_state("parado", "")
    assert answers == [None]
    assert win.connect_btn.cget("text") == "Conectar"


class _FakeDialog:
    """Substitui o LoginDialog (evita criar/destruir Toplevels, instável no Tk/Windows)."""
    errors: list = []

    def __init__(self, master, kind, done, error=None):
        _FakeDialog.errors.append(error)
        self.answered = False

    def cancel(self):
        self.answered = True


def test_login_error_only_cached_inside_login_flow(window_factory, monkeypatch):
    import gui.app_window as app_window
    monkeypatch.setattr(_FakeDialog, "errors", [])
    monkeypatch.setattr(app_window, "LoginDialog", _FakeDialog)
    backend = FakeBackend()
    win = window_factory(backend)
    # erro do fluxo de login (erro -> aguardando_login): vai para o próximo diálogo
    win._on_state("aguardando_login", "")
    win._on_state("erro", "Código inválido.")
    win._on_state("aguardando_login", "")
    assert win._login_error and win._login_error[0] == "Código inválido."
    win._prompt("code", lambda _v: None)
    assert _FakeDialog.errors == ["Código inválido."]
    assert win._login_error is None  # consumido pelo diálogo
    win._close_dialogs()

    # erro final (sem novo pedido) não aparece num login futuro
    win._on_state("erro", "Senha incorreta: tentativas esgotadas.")
    assert win._login_error is None
    win.connect()
    win._on_state("conectando", "")
    win._on_state("aguardando_login", "")
    assert win._login_error is None


def test_connect_clears_cached_login_error(window_factory):
    backend = FakeBackend()
    win = window_factory(backend)
    win._on_state("erro", "Código inválido.")
    win._on_state("aguardando_login", "")
    assert win._login_error is not None
    win.connect()
    assert win._login_error is None


def test_send_test_timeout_resets_button(window_factory, monkeypatch):
    import gui.alerts_tab as alerts_tab
    backend = FakeBackend()
    win = window_factory(backend)
    errors = []
    monkeypatch.setattr(alerts_tab, "TEST_TIMEOUT_MS", 200)
    monkeypatch.setattr(alerts_tab.messagebox, "showerror",
                        lambda title, msg, **k: errors.append(msg))
    never = concurrent.futures.Future()
    monkeypatch.setattr(backend.service, "send_test_notification", lambda: never)
    tab = win.alerts_tab
    tab.send_test()
    assert tab.test_btn.cget("text") == "Enviando..."
    assert pump(win, lambda: tab.test_btn.cget("text") != "Enviando...", timeout=5)
    assert tab.test_btn.cget("state") == "normal"
    assert errors and "Tempo esgotado" in errors[0]
    never.set_result(True)  # resposta atrasada é ignorada (sem 2º diálogo)
    pump(win, lambda: False, timeout=0.2)
    assert len(errors) == 1


def test_destroy_closes_service(window_factory):
    backend = FakeBackend()
    win = window_factory(backend)
    win._destroy()
    assert backend.service.closed >= 1


class ManyTitlesBackend(FakeBackend):
    def __init__(self):
        super().__init__()
        self.limits = []

    def suggest_titles(self, prefix, limit=8):
        self.limits.append(limit)
        return [f"Cafeteira Modelo {i:02d} " + ("Extra Longa " * 30 if i == 3 else "")
                for i in range(limit)]


def test_suggestion_popup_scrolls_and_picks(window_factory, monkeypatch):
    backend = ManyTitlesBackend()
    win = window_factory(backend)
    tab = win.search_tab
    popup = tab.suggest_popup
    monkeypatch.setattr(tab, "focus_get", lambda: tab.entry)
    tab.set_query("ca")
    tab._fetch_suggestions()
    assert pump(win, lambda: popup.visible)
    assert backend.limits == [50]
    assert popup.listbox.size() == 50
    assert popup.count_lbl.cget("text").startswith("50+ produtos")
    assert int(popup.listbox.cget("height")) <= 10
    assert popup.scrollbar.winfo_manager() == "pack"
    assert popup._truncated[3] and popup.listbox.get(3).endswith("…")

    # teclado: ↓ seleciona e rola para manter visível; PgDn pula uma página
    for _ in range(12):
        tab._on_down(None)
    assert popup.selected_index() == 11
    win.update()
    first, last = popup.listbox.yview()
    assert first > 0.0  # rolou
    tab._page_selection(1)
    assert popup.selected_index() > 11
    for _ in range(4):
        tab._page_selection(-1)
    assert popup.selected_index() == 0

    # roda do mouse rola a lista e não propaga (break)
    class Ev:
        delta = -120
    popup.listbox.yview_moveto(0)
    assert popup._on_wheel(Ev()) == "break"
    win.update()
    assert popup.listbox.yview()[0] > 0.0

    # Esc fecha; Enter com seleção escolhe e busca
    assert tab._on_escape(None) == "break"
    assert not popup.visible
    tab._fetch_suggestions()
    assert pump(win, lambda: popup.visible)
    tab._on_down(None)
    tab._on_down(None)
    tab._on_return(None)
    assert not popup.visible
    assert tab.entry.get() == "Cafeteira Modelo 01"
    assert pump(win, lambda: tab._query == "Cafeteira Modelo 01")
