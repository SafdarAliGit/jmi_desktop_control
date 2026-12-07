import hashlib
import threading

import pytest

pytest.importorskip("PySide6")


@pytest.mark.qt
def test_run_bg_callbacks_run_on_gui_thread(qtbot):
    """Callbacks update widgets, so they must run on the GUI thread. This holds because the signals object is created in
    the GUI thread (PySide6 runs a lambda slot in the sender's thread) — keep it that way."""
    from jmi_control.ui.workers import run_bg
    seen = {}
    run_bg(lambda: 42, lock=False, on_done=lambda v: seen.update(done=(v, threading.get_ident())))
    run_bg(lambda: 1 / 0, lock=False, on_error=lambda e: seen.update(err=threading.get_ident()))
    qtbot.waitUntil(lambda: "done" in seen and "err" in seen, timeout=5000)
    assert seen["done"] == (42, threading.get_ident()) and seen["err"] == threading.get_ident()


def test_verify_package(tmp_path):
    from jmi_control.package_verify import verify_package
    pkg = tmp_path / "JobMarketIntel-Setup-1.0.1-x86_64.AppImage"
    pkg.write_bytes(b"payload")
    assert verify_package(pkg)[0] == "unverified"
    digest = hashlib.sha256(b"payload").hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{digest}  {pkg.name}\n")
    assert verify_package(pkg)[0] == "ok"
    (tmp_path / f"{pkg.name}.sha256").write_text("0" * 64 + f"  {pkg.name}\n")   # sidecar wins and does not match
    assert verify_package(pkg)[0] == "mismatch"
