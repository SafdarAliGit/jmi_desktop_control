"""Service definitions for the JMI processes. No Django imports — works when the backend is broken."""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..contract import AppPaths, app_dir, frontend_dist, project_dir, python_executable


def http_ok(url: str, timeout: float = 1.5, expect: str | None = None) -> tuple[bool, str]:
    """GET url; healthy only if HTTP 200 AND (optionally) the body contains ``expect`` —
    so another program listening on the same port is never mistaken for a JMI service."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - loopback only
            body = r.read(4000).decode("utf-8", "replace")
            if r.status != 200:
                return False, f"HTTP {r.status}"
            if expect and expect not in body:
                return False, "a different program is answering on this port"
            return True, "healthy"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:200]


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def heartbeat_ok(paths: AppPaths, name: str, max_age: float = 30) -> tuple[bool, str]:
    f = paths.run / f"{name}.heartbeat"
    try:
        pid, ts, *_ = f.read_text().split() + [""]
        age = time.time() - float(ts)
        return age < max_age, f"heartbeat {age:.0f}s ago"
    except (OSError, ValueError):
        return False, "no heartbeat"


def network_feature_enabled(paths: AppPaths, *features: str) -> bool:
    try:
        pol = json.loads(paths.netpolicy_file.read_text())
        return bool(pol.get("online_mode")) and any(pol.get("features", {}).get(f) for f in features)
    except (OSError, ValueError):
        return False


@dataclass
class ServiceSpec:
    name: str
    label: str
    kind: str = "process"            # process | virtual | external
    command: Callable[[dict, AppPaths], list[str]] | None = None
    health: Callable[[dict, AppPaths], tuple[bool, str]] | None = None
    port: Callable[[dict], int | None] = lambda cfg: None
    enabled: Callable[[dict, AppPaths], tuple[bool, str]] = lambda cfg, p: (True, "")
    stop_file: bool = False          # supports graceful stop via run/<name>.stop
    auto_start: bool = True
    needs_project: bool = False   # verify the Django project environment before starting
    cwd: Callable[[dict], Path] | None = None
    env: dict = field(default_factory=dict)


def _manage(cfg) -> list[str]:
    return [python_executable(cfg), "-m", "backend.manage"]


def default_specs() -> dict[str, ServiceSpec]:
    def web_cmd(cfg, p):
        srv = cfg["server"]
        host = "0.0.0.0" if srv.get("allow_lan") else "127.0.0.1"
        return [python_executable(cfg), "-m", "waitress", f"--listen={host}:{srv['web_port']}", "--threads=8",
                "--channel-timeout=300", "backend.config.wsgi:application"]

    def nlp_cmd(cfg, p):
        return [python_executable(cfg), "-m", "ai_engine.server", "--port", str(cfg["server"]["nlp_port"])]

    def frontend_health(cfg, p):
        if cfg["frontend"].get("dev_mode"):
            return http_ok(f"http://127.0.0.1:{cfg['frontend']['dev_port']}/", expect="Job Market Intelligence")
        dist = frontend_dist(cfg)
        if not (dist / "index.html").exists():
            return False, f"built frontend not found at {dist}"
        if not cfg["frontend"].get("serve", True):
            return False, "serving disabled"
        ok, why = http_ok(f"http://127.0.0.1:{cfg['server']['web_port']}/", expect="Job Market Intelligence")
        return ok, "served by backend" if ok else why

    def db_health(cfg, p):
        if cfg["database"].get("engine") == "postgresql":
            ok = port_in_use(int(cfg["database"]["pg_port"]), cfg["database"]["pg_host"])
            return ok, f"PostgreSQL {cfg['database']['pg_host']}:{cfg['database']['pg_port']} {'reachable' if ok else 'unreachable'}"
        if not p.db_file.exists():
            return False, "database file missing"
        return True, f"SQLite · {p.db_file.stat().st_size / 1e6:.1f} MB"

    def ollama_exe(cfg):
        return cfg.get("ollama", {}).get("executable") or shutil.which("ollama")

    def frontend_cmd(cfg, p):
        npm = shutil.which("npm") or "npm"
        return [npm, "run", "dev", "--", "--port", str(cfg["frontend"]["dev_port"]), "--strictPort"]

    return {
        "nlp": ServiceSpec("nlp", "AI/NLP engine", command=nlp_cmd, needs_project=True, port=lambda c: c["server"]["nlp_port"],
                           health=lambda c, p: http_ok(f"http://127.0.0.1:{c['server']['nlp_port']}/health", expect='"engine_version"')),
        "web": ServiceSpec("web", "Django backend", command=web_cmd, needs_project=True, port=lambda c: c["server"]["web_port"],
                           health=lambda c, p: http_ok(f"http://127.0.0.1:{c['server']['web_port']}/api/v1/health", expect='"db": true')),
        "worker": ServiceSpec("worker", "Background worker", command=lambda c, p: _manage(c) + ["run_worker"], needs_project=True,
                              health=lambda c, p: heartbeat_ok(p, "worker"), stop_file=True),
        "collector": ServiceSpec("collector", "Job scraper / collector", command=lambda c, p: _manage(c) + ["run_collector"], needs_project=True,
                                 health=lambda c, p: heartbeat_ok(p, "collector"), stop_file=True,
                                 enabled=lambda c, p: (True, "") if network_feature_enabled(p, "search_api", "scraping")
                                 else (False, "Disabled — offline mode")),
        "frontend": ServiceSpec("frontend", "React frontend", kind="virtual", health=frontend_health,
                                command=frontend_cmd, cwd=lambda c: (project_dir(c) or app_dir(c)) / "frontend", auto_start=False,
                                port=lambda c: c["frontend"]["dev_port"] if c["frontend"].get("dev_mode") else None),
        "database": ServiceSpec("database", "Database", kind="virtual", health=db_health),
        "ollama": ServiceSpec("ollama", "Ollama (optional)", kind="external", auto_start=False,
                              command=lambda c, p: [ollama_exe(c) or "ollama", "serve"],
                              health=lambda c, p: http_ok("http://127.0.0.1:11434/api/tags", expect='"models"'),
                              enabled=lambda c, p: (bool(ollama_exe(c)), "" if ollama_exe(c) else "Ollama not installed")),
    }


def child_env(cfg: dict) -> dict:
    env = dict(os.environ)
    root = str(app_dir(cfg))
    if root:
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings.prod")
    env["PYTHONUNBUFFERED"] = "1"
    env["JMI_SUPERVISED"] = "1"
    env.pop("JMI_NLP_INPROCESS", None)
    env.pop("JMI_TASKS_EAGER", None)
    if sys.platform == "win32":
        env.setdefault("PYTHONIOENCODING", "utf-8")
    return env
