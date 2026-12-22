# The optional CPU-core mask (cpu_affinity under HKCU\Software\SKETS Studio\Trace PDF Machine, or the old place
# HKCU\Software\SKETS Studio\Trace PDF) that keeps Trace PDF off a faulty core.
# The job-object case (affinity refused or ignored, CPU Sets used instead) needs a Windows job and a 4 s CPU sample, so it was
# proved by hand on 7 December 2026; see the handoff, "CPU mask inside a Windows job".
import ctypes
import sys
from ctypes import wintypes

import pytest

from app.core import isolated

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def current_mask():
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
    p, s = ctypes.c_size_t(), ctypes.c_size_t()
    k.GetProcessAffinityMask(k.GetCurrentProcess(), ctypes.byref(p), ctypes.byref(s))
    return p.value, s.value


def test_cpu_set_ids_one_per_allowed_cpu():
    _, system = current_mask()
    mask = system & ~0b11            # every CPU but the first two
    assert len(isolated._cpu_set_ids(system)) == bin(system).count("1")
    assert len(isolated._cpu_set_ids(mask)) == bin(mask).count("1")


def test_no_setting_means_no_change(monkeypatch):
    monkeypatch.setattr(isolated, "cpu_mask", lambda: None)
    assert isolated.apply_cpu_mask() is None


def test_mask_read_from_own_key_first_then_old_place(monkeypatch):
    # a fake winreg: the user's real registry is never read or written by this test
    import types
    values = {}

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    def open_key(_root, path):
        if path not in values:
            raise FileNotFoundError(path)
        return Key(path)

    monkeypatch.setitem(sys.modules, "winreg", types.SimpleNamespace(
        HKEY_CURRENT_USER=0, OpenKey=open_key, QueryValueEx=lambda key, _name: (values[key.path], 1)))
    own, old = isolated.MASK_KEYS
    assert isolated.cpu_mask() is None
    values[old] = "FF"                 # only the old place (the app's settings key)
    assert isolated.cpu_mask() == 0xFF
    values[own] = "FFFFFCFF"           # the own key wins
    assert isolated.cpu_mask() == 0xFFFFFCFF
    values[own] = "not hex"            # a broken own value falls back to the old place
    assert isolated.cpu_mask() == 0xFF


def test_mask_is_applied_and_says_how(monkeypatch):
    mask, _ = current_mask()         # the mask already in force, so the test process runs exactly as before
    monkeypatch.setattr(isolated, "cpu_mask", lambda: mask)
    assert isolated.apply_cpu_mask() == mask
    assert isolated.CPU_MASK_HOW in ("affinity", "CPU Sets")
