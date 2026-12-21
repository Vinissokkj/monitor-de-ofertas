"""LoginBridge e UiDispatcher: entrega entre threads (sem Tk)."""
import threading
import time

from monitor.gui.dispatcher import UiDispatcher
from monitor.gui.login_bridge import CODE, PASSWORD, PHONE, LoginBridge


class FakeUi:
    """Simula a thread do Tk: um loop que drena o dispatcher."""

    def __init__(self, answer_for):
        self.dispatcher = UiDispatcher()
        self.answer_for = answer_for
        self.asked = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def prompt(self, kind, done):
        self.asked.append((kind, threading.current_thread()))
        ans = self.answer_for(kind)
        if ans != "__hold__":
            done(ans)

    def _loop(self):
        while not self.stop.is_set():
            self.dispatcher.drain()
            time.sleep(0.005)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.thread.join(2)


def ask_in_thread(fn):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", fn()))
    t.start()
    t.join(5)
    assert not t.is_alive()
    return out["v"]


def test_answers_are_delivered_from_ui_thread():
    answers = {PHONE: " +5521999999999 ", CODE: "12345", PASSWORD: " s3nha "}
    with FakeUi(answers.get) as ui:
        bridge = LoginBridge(ui.dispatcher.post, ui.prompt, timeout=5)
        assert ask_in_thread(bridge.ask_phone) == "+5521999999999"
        assert ask_in_thread(bridge.ask_code) == "12345"
        assert ask_in_thread(bridge.ask_password) == " s3nha "  # senha não é alterada
    assert [k for k, _ in ui.asked] == [PHONE, CODE, PASSWORD]
    assert all(t is ui.thread for _, t in ui.asked)


def test_cancel_returns_none():
    with FakeUi(lambda k: None) as ui:
        bridge = LoginBridge(ui.dispatcher.post, ui.prompt, timeout=5)
        assert ask_in_thread(bridge.ask_phone) is None
    with FakeUi(lambda k: "   ") as ui:
        bridge = LoginBridge(ui.dispatcher.post, ui.prompt, timeout=5)
        assert ask_in_thread(bridge.ask_code) is None


def test_cancel_all_releases_blocked_caller():
    with FakeUi(lambda k: "__hold__") as ui:
        bridge = LoginBridge(ui.dispatcher.post, ui.prompt, timeout=10)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("v", bridge.ask_code()))
        t.start()
        for _ in range(200):
            if ui.asked:
                break
            time.sleep(0.01)
        assert bridge.pending_count == 1
        bridge.cancel_all(close=True)
        t.join(2)
        assert not t.is_alive() and out["v"] is None
        assert bridge.pending_count == 0
        # fechada: novos pedidos retornam None na hora, sem abrir diálogo
        n = len(ui.asked)
        assert ask_in_thread(bridge.ask_phone) is None
        assert len(ui.asked) == n


def test_timeout_returns_none():
    with FakeUi(lambda k: "__hold__") as ui:
        bridge = LoginBridge(ui.dispatcher.post, ui.prompt, timeout=0.1)
        assert ask_in_thread(bridge.ask_password) is None


def test_prompt_exception_returns_none():
    def boom(kind, done):
        raise RuntimeError("x")
    d = UiDispatcher()
    bridge = LoginBridge(d.post, boom, timeout=5)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", bridge.ask_phone()))
    t.start()
    deadline = time.time() + 2
    while t.is_alive() and time.time() < deadline:
        d.drain()
        time.sleep(0.01)
    assert out["v"] is None


def test_ask_on_main_thread_does_not_block():
    bridge = LoginBridge(lambda fn: None, lambda k, d: None, timeout=None)
    assert bridge.ask_phone() is None


def test_dispatcher_run_async_and_errors():
    d = UiDispatcher()
    results, errors = [], []
    d.run_async(lambda: 41 + 1, on_done=results.append).join(2)
    d.run_async(lambda: 1 / 0, on_error=errors.append).join(2)
    assert d.drain() == 2
    assert results == [42] and isinstance(errors[0], ZeroDivisionError)
    d.post(lambda: 1 / 0)  # exceção na tarefa não derruba o drain
    d.post(lambda: results.append("ok"))
    assert d.drain() == 2 and results[-1] == "ok"
    d.close()
    d.post(lambda: results.append("ignorado"))
    assert d.drain() == 0
