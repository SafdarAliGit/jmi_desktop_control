"""Runtime contract shared with the Django project and the installer (file-level, no code sharing).

Layout (identical in all three projects — keep in sync with documentation/runtime-contract.md):
  JMI_HOME set   -> everything under that directory: data/ config/ logs/ run/
  Windows        -> %LOCALAPPDATA%\\JobMarketIntel\\{data,logs,run}, config in %APPDATA%\\JobMarketIntel
  Linux          -> ~/.local/share/jobmarketintel/{data}, ~/.config/jobmarketintel, ~/.local/state/jobmarketintel/{logs,run}
Files: config/config.toml, config/secret.key (Fernet), data/jmi.sqlite3, data/backups/, run/state.json,
       run/netpolicy.json, run/<service>.heartbeat, run/<service>.stop, <root>/install.json
"""
from __future__ import annotations

import copy
import json
import os
import stat
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import platformdirs
import tomli_w

APP_NAME = "JobMarketIntel"
APP_DISPLAY_NAME = "AI Job Market Intelligence"


@dataclass(frozen=True)
class AppPaths:
    root: Path
    data: Path
    config: Path
    logs: Path
    run: Path

    @property
    def db_file(self) -> Path:
        return self.data / "jmi.sqlite3"

    @property
    def backups(self) -> Path:
        return self.data / "backups"

    @property
    def config_file(self) -> Path:
        return self.config / "config.toml"

    @property
    def state_file(self) -> Path:
        return self.run / "state.json"

    @property
    def netpolicy_file(self) -> Path:
        return self.run / "netpolicy.json"

    @property
    def install_file(self) -> Path:
        return self.root / "install.json"

    def ensure(self) -> "AppPaths":
        for p in (self.root, self.data, self.config, self.logs, self.run, self.backups):
            p.mkdir(parents=True, exist_ok=True)
        return self


def get_paths() -> AppPaths:
    home = os.environ.get("JMI_HOME")
    if home:
        h = Path(home).expanduser().resolve()
        return AppPaths(root=h, data=h / "data", config=h / "config", logs=h / "logs", run=h / "run")
    if os.name == "nt":
        local = Path(platformdirs.user_data_dir(APP_NAME, appauthor=False, roaming=False))
        roaming = Path(platformdirs.user_config_dir(APP_NAME, appauthor=False, roaming=True))
        return AppPaths(root=local, data=local / "data", config=roaming, logs=local / "logs", run=local / "run")
    slug = APP_NAME.lower()
    data_home = Path(platformdirs.user_data_dir(slug, appauthor=False))
    state = Path(platformdirs.user_state_dir(slug, appauthor=False))
    return AppPaths(root=data_home, data=data_home / "data", config=Path(platformdirs.user_config_dir(slug, appauthor=False)),
                    logs=state / "logs", run=state / "run")


# ------------------------------------------------------------------ config.toml
DEFAULTS = {
    "server": {"host": "127.0.0.1", "web_port": 8740, "nlp_port": 8741, "allow_lan": False},
    "database": {"engine": "sqlite", "pg_host": "127.0.0.1", "pg_port": 5432, "pg_name": "jmi", "pg_user": "jmi",
                 "pg_password_encrypted": ""},
    "frontend": {"serve": True, "dist_dir": "", "dev_mode": False, "dev_port": 5173},
    "nlp": {"mode": "service", "spacy_model": "en_core_web_sm"},
    "runtime": {"python": "", "app_dir": "", "project_dir": ""},
    "desktop": {"on_close": "ask", "auto_restart": True},
    "ollama": {"executable": ""},
}


def _merge(base, override):
    out = copy.deepcopy(base)
    for k, v in override.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path | None = None) -> dict:
    path = path or get_paths().config_file
    data = {}
    if path.exists():
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    return _merge(DEFAULTS, data)


def update_config(changes: dict, path: Path | None = None) -> dict:
    path = path or get_paths().config_file
    cfg = _merge(load_config(path), changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as fh:
        tomli_w.dump(cfg, fh)
    os.replace(tmp, path)
    return cfg


class ProjectNotConfigured(RuntimeError):
    """The Control Board does not know where the Django project / its Python environment is."""


def _venv_python(folder: Path) -> Path | None:
    for c in (folder / ".venv" / "bin" / "python", folder / ".venv" / "Scripts" / "python.exe",
              folder / "venv" / "bin" / "python", folder / "venv" / "Scripts" / "python.exe"):
        if c.exists():
            return c
    return None


def python_executable(cfg: dict | None = None) -> str:
    """Interpreter of the Django project's environment. Never falls back to the Control Board's own Python."""
    cfg = cfg or load_config()
    py = cfg["runtime"].get("python")
    if py:
        return py
    pd = cfg["runtime"].get("project_dir") or os.environ.get("JMI_PROJECT_DIR")
    if pd and _venv_python(Path(pd)):
        return str(_venv_python(Path(pd)))
    raise ProjectNotConfigured(
        f"The Django project is not configured for this data folder ({get_paths().config_file}). "
        "Use 'Locate Django project…' (Settings) or run: jmi-control --project /path/to/jobmarketintel")


def is_configured(cfg: dict | None = None) -> bool:
    try:
        python_executable(cfg)
        app_dir(cfg)
        return True
    except (ProjectNotConfigured, RuntimeError):
        return False


def verify_project(python: str, app: str, timeout: int = 60) -> tuple[bool, str]:
    """Check that ``python`` can import the Django project located at ``app`` (and its server)."""
    import subprocess
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import django, waitress, backend, ai_engine; "
            "print('Django', django.get_version(), '| project at', __import__('os').path.dirname(backend.__file__))")
    try:
        r = subprocess.run([python, "-c", code, app], capture_output=True, text=True, timeout=timeout, cwd=app)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"cannot run {python}: {exc}"
    if r.returncode != 0:
        return False, (r.stderr.strip().splitlines() or ["unknown error"])[-1]
    return True, r.stdout.strip()


def configure_project(folder: str | Path, python: str | None = None) -> dict:
    """Point the Control Board at a Django project source folder (development) and verify it."""
    folder = Path(folder).expanduser().resolve()
    if not (folder / "backend" / "manage.py").exists():
        raise ProjectNotConfigured(f"{folder} is not the JMI Django project (backend/manage.py not found)")
    py = python or (str(_venv_python(folder)) if _venv_python(folder) else None)
    if not py:
        raise ProjectNotConfigured(f"no virtual environment found in {folder} (.venv/ or venv/); choose the Python interpreter")
    ok, msg = verify_project(py, str(folder))
    if not ok:
        raise ProjectNotConfigured(f"{py} cannot run the project: {msg}")
    update_config({"runtime": {"python": py, "app_dir": str(folder), "project_dir": str(folder)}})
    init = initialize_database() if not database_ready() else ""
    return {"python": py, "app_dir": str(folder), "detail": msg, "initialized": init}


def _manage(*args, env_extra: dict | None = None, timeout: int = 900):
    import subprocess
    cfg = load_config()
    env = dict(os.environ)
    env.update({"PYTHONPATH": str(app_dir(cfg)), "DJANGO_SETTINGS_MODULE": "backend.config.settings.prod", **(env_extra or {})})
    return subprocess.run([python_executable(cfg), "-m", "backend.manage", *args], capture_output=True, text=True,  # noqa: S603
                          timeout=timeout, env=env, cwd=str(app_dir(cfg)))


def database_ready() -> bool:
    """True when the SQLite database exists and has the project's tables (PostgreSQL: assumed managed)."""
    if load_config()["database"].get("engine") != "sqlite":
        return True
    import sqlite3
    db = get_paths().db_file
    if not db.exists():
        return False
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return con.execute("SELECT 1 FROM sqlite_master WHERE name='jobs_job'").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def initialize_database() -> str:
    """Create/upgrade the project database and seed reference vocabularies via the project's own commands."""
    out = []
    for args in (("migrate", "--noinput"), ("seed_reference",)):
        r = _manage(*args)
        if r.returncode != 0:
            raise ProjectNotConfigured(f"'{' '.join(args)}' failed: {(r.stderr.strip().splitlines() or ['?'])[-1]}")
        out.append((r.stdout.strip().splitlines() or [""])[-1])
    return " | ".join(out)


def has_users() -> bool:
    import sqlite3
    if load_config()["database"].get("engine") != "sqlite":
        return True
    try:
        con = sqlite3.connect(f"file:{get_paths().db_file}?mode=ro", uri=True)
        try:
            return con.execute("SELECT COUNT(*) FROM accounts_user").fetchone()[0] > 0
        finally:
            con.close()
    except sqlite3.Error:
        return False


def create_admin(username: str, password: str, email: str = "") -> tuple[bool, str]:
    r = _manage("create_admin", "--username", username, "--email", email, "--reset", env_extra={"JMI_ADMIN_PASSWORD": password})
    msg = (r.stdout + r.stderr).strip().splitlines()
    return r.returncode == 0, (msg[-1] if msg else "")


def app_dir(cfg: dict | None = None) -> Path:
    """Directory containing the project's importable packages (backend/, ai_engine/, …)."""
    cfg = cfg or load_config()
    d = cfg["runtime"].get("app_dir") or cfg["runtime"].get("project_dir") or os.environ.get("JMI_PROJECT_DIR")
    if not d:
        raise ProjectNotConfigured("Django project location unknown: use 'Locate Django project…' in Settings, "
                                   "run 'jmi-control --project /path/to/jobmarketintel', or install with the JMI installer")
    return Path(d)


def project_dir(cfg: dict | None = None) -> Path | None:
    """Source checkout of the project (development only; needed for the Vite dev server)."""
    cfg = cfg or load_config()
    d = cfg["runtime"].get("project_dir") or os.environ.get("JMI_PROJECT_DIR")
    return Path(d) if d else None


def frontend_dist(cfg: dict | None = None) -> Path:
    cfg = cfg or load_config()
    d = cfg["frontend"].get("dist_dir")
    if d:
        return Path(d)
    pd = project_dir(cfg)
    return (pd / "frontend" / "dist") if pd else Path("frontend/dist")


# ------------------------------------------------------------------ secrets (same key file as the project)
def _fernet():
    from cryptography.fernet import Fernet
    key_file = get_paths().config / "secret.key"
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
        if os.name != "nt":
            os.chmod(key_file, stat.S_IRUSR | stat.S_IWUSR)
    return Fernet(key_file.read_bytes().strip())


def encrypt_str(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt_str(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode() if token else ""


# ------------------------------------------------------------------ other contract files
def network_features() -> dict:
    try:
        pol = json.loads(get_paths().netpolicy_file.read_text())
        return {"online_mode": bool(pol.get("online_mode")), **{k: bool(v) for k, v in pol.get("features", {}).items()}}
    except (OSError, ValueError):
        return {"online_mode": False}


def install_info() -> dict:
    try:
        return json.loads(get_paths().install_file.read_text())
    except (OSError, ValueError):
        return {}


def installer_command() -> list[str] | None:
    """Command that runs the independently installed JMI installer (recorded in install.json)."""
    cmd = install_info().get("installer_cmd")
    return list(cmd) if cmd else None
