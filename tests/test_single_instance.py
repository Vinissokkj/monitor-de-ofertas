import sys

import pytest

import app


def test_first_instance_is_not_already_running():
    calls = []

    def create_mutex(attrs, owner, name):
        calls.append((attrs, owner, name))
        return 1234

    handle, exists = app.is_already_running(create_mutex, lambda: 0)
    assert handle == 1234
    assert exists is False
    assert calls == [(None, False, app.MUTEX_NAME)]


def test_second_instance_detected_by_error_already_exists():
    handle, exists = app.is_already_running(lambda *a: 99, lambda: app.ERROR_ALREADY_EXISTS)
    assert handle == 99
    assert exists is True


def test_failed_create_mutex_does_not_block():
    handle, exists = app.is_already_running(lambda *a: None, lambda: app.ERROR_ALREADY_EXISTS)
    assert exists is False


def test_noop_outside_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert app.acquire_single_instance() is True


@pytest.mark.skipif(sys.platform != "win32", reason="mutex nomeado só no Windows")
def test_real_mutex_second_acquire_in_same_process():
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    name = r"Local\MonitorDeOfertas.Test.%d" % id(k)
    h1, e1 = app.is_already_running(k.CreateMutexW, ctypes.get_last_error, name)
    h2, e2 = app.is_already_running(k.CreateMutexW, ctypes.get_last_error, name)
    try:
        assert (e1, e2) == (False, True)
    finally:
        k.CloseHandle(wintypes.HANDLE(h1))
        k.CloseHandle(wintypes.HANDLE(h2))
