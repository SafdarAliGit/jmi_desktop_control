"""Supervisor tests with throw-away dummy services (no Django needed)."""
import socket
import sys
import time

import pytest

from jmi_control.contract import get_paths
from jmi_control.supervisor.manager import Supervisor
from jmi_control.supervisor.services import ServiceSpec, http_ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    paths = get_paths().ensure()
    port = free_port()
    cfg = {"server": {"web_port": port, "nlp_port": free_port(), "allow_lan": False},
           "frontend": {"serve": True, "dev_mode": False, "dev_port": 5173, "dist_dir": ""},
           "database": {"engine": "sqlite"}, "nlp": {"mode": "service"}, "runtime": {"python": sys.executable, "app_dir": str(tmp_path)},
           "desktop": {"auto_restart": True, "on_close": "ask"}, "ollama": {"executable": ""}}
    marker = tmp_path / "crash_once"
    specs = {
        "http": ServiceSpec("http", "Dummy HTTP", port=lambda c: c["server"]["web_port"],
                            command=lambda c, p: [sys.executable, "-m", "http.server", str(c["server"]["web_port"]), "--bind", "127.0.0.1"],
                            health=lambda c, p: http_ok(f"http://127.0.0.1:{c['server']['web_port']}/")),
        "crasher": ServiceSpec("crasher", "Crashes", command=lambda c, p: [sys.executable, "-c",
                               f"import os,sys,time; p=r'{marker}';\nif not os.path.exists(p): open(p,'w').close(); sys.exit(3)\ntime.sleep(60)"]),
        "sleeper": ServiceSpec("sleeper", "Sleeper", command=lambda c, p: [sys.executable, "-c", "import time; time.sleep(60)"],
                               enabled=lambda c, p: (False, "Disabled — offline mode")),
    }
    return Supervisor(paths=paths, specs=specs, cfg=cfg), cfg, paths


def wait(pred, t=15):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.2)
    return False


def test_start_health_stop(env):
    sup, cfg, paths = env
    ok, msg = sup.start("http")
    assert ok, msg
    assert wait(lambda: sup.health("http")[0])
    st = sup.status("http")
    assert st["state"] == "running" and st["pid"]
    assert (paths.state_file).exists()
    ok, msg = sup.stop("http")
    assert ok and not sup.is_running("http")


def test_port_conflict_detected(env):
    sup, cfg, _ = env
    s = socket.socket()
    s.bind(("127.0.0.1", cfg["server"]["web_port"]))
    s.listen()
    try:
        ok, msg = sup.start("http")
        assert not ok and "already in use" in msg
    finally:
        s.close()


def test_reattach_after_control_board_restart(env):
    sup, cfg, paths = env
    sup.start("http")
    pid = sup.rt["http"].pid
    sup2 = Supervisor(paths=paths, specs=sup.specs, cfg=cfg)   # simulates reopening the Control Board
    assert sup2.is_running("http") and sup2.rt["http"].pid == pid
    sup2.stop("http")
    assert not sup.is_running("http")


def test_pid_reuse_guard(env):
    sup, cfg, paths = env
    sup.start("http")
    sup.rt["http"].create_time -= 1000  # pretend the PID now belongs to another program
    assert not sup.is_running("http")
    sup.rt["http"].create_time += 1000
    sup.stop("http")


def test_crash_detection_and_auto_restart(env, monkeypatch):
    import jmi_control.supervisor.manager as M
    monkeypatch.setattr(M, "BACKOFF", [0, 0, 0])
    sup, cfg, _ = env
    sup.start("crasher")
    assert wait(lambda: not sup.is_running("crasher"))
    events = sup.poll() + sup.poll()
    assert any("exited unexpectedly" in e for e in events)
    assert any("Restarting" in e for e in events)
    assert wait(lambda: sup.is_running("crasher"))
    assert sup.status("crasher")["restarts"] == 1
    sup.stop("crasher")
    assert not any("unexpectedly" in e for e in sup.poll())  # intentional stop is not a crash


def test_gives_up_after_repeated_crashes(env, monkeypatch):
    import jmi_control.supervisor.manager as M
    monkeypatch.setattr(M, "BACKOFF", [0, 0, 0])
    sup, cfg, _ = env
    sup.specs["crasher"].command = lambda c, p: [sys.executable, "-c", "import sys; sys.exit(1)"]
    sup.start("crasher")
    for _ in range(12):
        wait(lambda: not sup.is_running("crasher"), 5)
        sup.poll()
        time.sleep(0.2)
        if sup.rt["crasher"].failed:
            break
    assert sup.status("crasher")["state"] == "failed"


def test_disabled_service_not_started(env):
    sup, cfg, _ = env
    ok, msg = sup.start("sleeper")
    assert not ok and "offline" in msg
    assert sup.status("sleeper")["state"] == "disabled"


def test_health_rejects_foreign_program(env):
    sup, cfg, _ = env
    sup.start("http")
    assert wait(lambda: http_ok(f"http://127.0.0.1:{cfg['server']['web_port']}/")[0])
    ok, why = http_ok(f"http://127.0.0.1:{cfg['server']['web_port']}/", expect='"engine_version"')
    assert not ok and "different program" in why
    sup.stop("http")
