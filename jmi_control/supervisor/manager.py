"""Process supervisor: start/stop/restart, PID tracking with create_time, crash detection,
auto-restart with backoff, port-conflict detection and graceful shutdown."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

import psutil

from ..contract import AppPaths, ProjectNotConfigured, app_dir, get_paths, load_config, verify_project

from .services import ServiceSpec, child_env, default_specs, port_in_use

START_ORDER = ["nlp", "web", "worker", "collector"]
BACKOFF = [2, 5, 15]
MAX_CRASHES, CRASH_WINDOW = 3, 300


@dataclass
class Runtime:
    pid: int | None = None
    create_time: float | None = None
    started_at: float | None = None
    restarts: int = 0
    crashes: list = field(default_factory=list)
    failed: bool = False
    expected_stop: bool = False
    next_restart: float | None = None
    health_fail: int = 0
    last_health: tuple = (False, "")
    managed: bool = True             # False = found running but not started by us (external)


class Supervisor:
    def __init__(self, paths: AppPaths | None = None, specs: dict[str, ServiceSpec] | None = None, cfg: dict | None = None):
        self.paths = (paths or get_paths()).ensure()
        self.specs = specs or default_specs()
        self._cfg = cfg
        self.rt: dict[str, Runtime] = {n: Runtime() for n in self.specs}
        self._popen: dict[str, subprocess.Popen] = {}
        self._load_state()

    # ---------------------------------------------------------------- config/state
    @property
    def cfg(self) -> dict:
        return self._cfg or load_config(self.paths.config_file)

    def _load_state(self):
        try:
            data = json.loads(self.paths.state_file.read_text())
        except (OSError, ValueError):
            data = {}
        for name, d in data.get("services", {}).items():
            if name not in self.rt or not d.get("pid"):
                continue
            if self._alive(d["pid"], d.get("create_time")):
                r = self.rt[name]
                r.pid, r.create_time, r.started_at = d["pid"], d.get("create_time"), d.get("started_at")
                r.restarts = d.get("restarts", 0)

    def save_state(self):
        data = {"updated": time.time(), "services": {n: {"pid": r.pid, "create_time": r.create_time, "started_at": r.started_at,
                                                         "restarts": r.restarts} for n, r in self.rt.items() if r.pid}}
        tmp = self.paths.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.paths.state_file)

    @staticmethod
    def _alive(pid, create_time=None) -> bool:
        try:
            p = psutil.Process(pid)
            if create_time and abs(p.create_time() - create_time) > 1.0:
                return False  # PID reused by another program
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def is_running(self, name) -> bool:
        r = self.rt[name]
        return bool(r.pid) and self._alive(r.pid, r.create_time)

    # ---------------------------------------------------------------- lifecycle
    def enabled(self, name) -> tuple[bool, str]:
        return self.specs[name].enabled(self.cfg, self.paths)

    def start(self, name: str) -> tuple[bool, str]:
        spec, r, cfg = self.specs[name], self.rt[name], self.cfg
        if spec.kind == "virtual" and not (name == "frontend" and cfg["frontend"].get("dev_mode")):
            return False, "not a separate process"
        ok, why = self.enabled(name)
        if not ok:
            return False, why
        if self.is_running(name):
            return True, "already running"
        try:
            cmd = spec.command(cfg, self.paths)
            cwd = str(spec.cwd(cfg) if spec.cwd else app_dir(cfg))
            env = {**child_env(cfg), **spec.env}
        except ProjectNotConfigured as exc:
            return False, str(exc)
        port = spec.port(cfg)
        if port and port_in_use(port):
            if spec.kind == "external":
                return True, "already running (external)"
            return False, f"port {port} is already in use by another program — change it in Settings"
        if spec.needs_project and not self._project_checked(cfg):
            return False, self._project_error
        log = open(self.paths.logs / f"{name}.out.log", "ab")
        log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} starting {name}: {' '.join(cmd)}\n".encode())
        log.flush()
        kwargs = dict(stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=cwd, env=env)
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True  # survives Control Board exit; own process group
        try:
            proc = subprocess.Popen(cmd, **kwargs)  # noqa: S603 - fixed commands from specs
        except OSError as exc:
            return False, f"could not start: {exc}"
        finally:
            log.close()
        self._popen[name] = proc
        r.pid, r.started_at, r.failed, r.expected_stop = proc.pid, time.time(), False, False
        r.health_fail, r.next_restart = 0, None
        try:
            r.create_time = psutil.Process(proc.pid).create_time()
        except psutil.Error:
            r.create_time = None
        r.managed = True
        self.save_state()
        return True, f"started (pid {proc.pid})"

    def stop(self, name: str, timeout: float = 10.0) -> tuple[bool, str]:
        spec, r = self.specs[name], self.rt[name]
        r.expected_stop, r.next_restart = True, None
        if not self.is_running(name):
            r.pid = None
            self.save_state()
            return True, "not running"
        pid = r.pid
        try:
            proc = psutil.Process(pid)
            children = proc.children(recursive=True)
        except psutil.NoSuchProcess:
            r.pid = None
            self.save_state()
            return True, "already exited"
        if spec.stop_file:
            (self.paths.run / f"{name}.stop").write_text(str(time.time()))
        if sys.platform != "win32":
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        elif not spec.stop_file:
            proc.terminate()
        gone, alive = psutil.wait_procs([proc], timeout=timeout)
        if alive:
            for p in alive + children:
                try:
                    p.kill()
                except psutil.Error:
                    pass
            psutil.wait_procs(alive, timeout=3)
        for c in children:
            try:
                if c.is_running():
                    c.kill()
            except psutil.Error:
                pass
        popen = self._popen.pop(name, None)
        if popen:
            try:
                popen.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        (self.paths.run / f"{name}.stop").unlink(missing_ok=True)
        r.pid = r.create_time = r.started_at = None
        self.save_state()
        return True, "stopped" if not alive else "killed after timeout"

    def restart(self, name: str) -> tuple[bool, str]:
        self.stop(name)
        if name == "web":
            self.apply_dev_migrations()
        return self.start(name)

    def apply_dev_migrations(self) -> tuple[bool, str]:
        """Source checkouts (runtime.project_dir set) get pending migrations applied before the web service starts.
        Installed systems are migrated by the installer (with a backup and on a copy)."""
        from ..contract import _manage, project_dir
        if not project_dir(self.cfg):
            return True, ""
        try:
            chk = _manage("migrate", "--check", timeout=120)
            if chk.returncode == 0:
                return True, ""
            r = _manage("migrate", "--noinput", timeout=600)
        except ProjectNotConfigured as exc:
            return False, str(exc)
        if r.returncode != 0:
            return False, "migrations failed: " + ((r.stderr.strip().splitlines() or ["?"])[-1])
        return True, "applied pending database migrations"

    def start_all(self) -> dict:
        out = {}
        ok, msg = self.apply_dev_migrations()
        if msg:
            out["migrations"] = (ok, msg)
        for n in START_ORDER:
            if n in self.specs and self.specs[n].auto_start:
                ok, why = self.enabled(n)
                out[n] = self.start(n) if ok else (False, why)
        return out

    def stop_all(self) -> dict:
        names = [n for n in reversed(START_ORDER) if n in self.specs] + [n for n in self.specs if n not in START_ORDER]
        return {n: self.stop(n) for n in names if self.is_running(n)}

    def running_services(self) -> list[str]:
        return [n for n in self.specs if self.is_running(n)]

    # ---------------------------------------------------------------- monitoring
    def health(self, name) -> tuple[bool, str]:
        spec = self.specs[name]
        if spec.health is None:
            return self.is_running(name), ""
        try:
            res = spec.health(self.cfg, self.paths)
        except Exception as exc:  # noqa: BLE001
            res = (False, str(exc)[:200])
        self.rt[name].last_health = res
        return res

    def status(self, name) -> dict:
        spec, r = self.specs[name], self.rt[name]
        en, why = self.enabled(name)
        running = self.is_running(name)
        ok, detail = r.last_health
        cpu = mem = None
        if running:
            try:
                p = psutil.Process(r.pid)
                cpu = p.cpu_percent(interval=None)
                mem = sum(x.memory_info().rss for x in [p] + p.children(recursive=True)) / 1e6
            except psutil.Error:
                pass
        if spec.kind == "virtual":
            state = "ok" if ok else "problem"
            if name == "frontend" and self.cfg["frontend"].get("dev_mode"):
                state = "running" if running and ok else ("starting" if running else "stopped")
        elif not en:
            state = "disabled"
        elif r.failed:
            state = "failed"
        elif running:
            state = "running" if ok else ("starting" if r.started_at and time.time() - r.started_at < 30 else "unhealthy")
        elif r.next_restart:
            state = "crashed"
        elif spec.kind == "external" and ok:
            state = "running"
            detail = "running (not managed by JMI)"
        else:
            state = "stopped"
        return {"name": name, "label": spec.label, "kind": spec.kind, "state": state, "pid": r.pid if running else None,
                "uptime": int(time.time() - r.started_at) if running and r.started_at else None, "cpu": cpu, "mem_mb": mem,
                "restarts": r.restarts, "health": ok, "detail": why if not en else detail, "port": spec.port(self.cfg)}

    def poll(self, auto_restart: bool | None = None) -> list[str]:
        """Detect crashes / failed health and restart with backoff. Returns event messages."""
        if auto_restart is None:
            auto_restart = self.cfg["desktop"].get("auto_restart", True)
        events, now = [], time.time()
        for name, spec in self.specs.items():
            if spec.kind != "process":
                self.health(name)
                continue
            r = self.rt[name]
            if r.pid and not self.is_running(name):
                code = None
                if name in self._popen:
                    code = self._popen[name].poll()
                    self._popen.pop(name, None)
                r.pid = None
                self.save_state()
                if not r.expected_stop:
                    r.crashes = [t for t in r.crashes if now - t < CRASH_WINDOW] + [now]
                    events.append(f"{spec.label} exited unexpectedly (code {code})")
                    if len(r.crashes) > MAX_CRASHES:
                        r.failed = True
                        events.append(f"{spec.label} crashed {len(r.crashes)} times in 5 minutes — giving up; see logs")
                    elif auto_restart:
                        r.next_restart = now + BACKOFF[min(len(r.crashes) - 1, len(BACKOFF) - 1)]
            elif r.pid:
                ok, _ = self.health(name)
                warm = r.started_at and now - r.started_at > 45
                r.health_fail = 0 if ok else r.health_fail + (1 if warm else 0)
                if r.health_fail >= 3 and auto_restart and not r.failed:
                    events.append(f"{spec.label} failed 3 health checks — restarting")
                    r.health_fail = 0
                    r.restarts += 1
                    self.stop(name)
                    r.expected_stop = False
                    self.start(name)
            else:
                self.health(name)
            if r.next_restart and now >= r.next_restart and not r.failed:
                r.next_restart = None
                r.restarts += 1
                ok, msg = self.start(name)
                events.append(f"Restarting {spec.label}: {msg}")
        return events

    _checked_for: tuple | None = None
    _project_error: str = ""

    def _project_checked(self, cfg) -> bool:
        """Verify once per configuration that the project interpreter can import the Django project."""
        key = (cfg["runtime"].get("python"), cfg["runtime"].get("app_dir"))
        if self._checked_for == key:
            return True
        from ..contract import python_executable
        ok, msg = verify_project(python_executable(cfg), str(app_dir(cfg)))
        if ok:
            self._checked_for, self._project_error = key, ""
            return True
        self._project_error = f"Django project environment is not usable: {msg}"
        return False

    def project_status(self) -> tuple[bool, str]:
        from ..contract import python_executable
        cfg = self.cfg
        try:
            py, app = python_executable(cfg), str(app_dir(cfg))
        except ProjectNotConfigured as exc:
            return False, str(exc)
        return True, f"{app}  (Python: {py})"

    def reset_failure(self, name):
        r = self.rt[name]
        r.failed, r.crashes, r.next_restart = False, [], None
