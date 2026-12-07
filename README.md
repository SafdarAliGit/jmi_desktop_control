# JMI Desktop Control Board

> **Double-click launchers**: `Setup`, `Run Control Board` (uses `../jobmarketintel/.jmi_dev` when next to the dev project), `Build Control Board` (→ `dist/`). Linux: the `.desktop` files · Windows: the `.bat` files. Scripts in `launchers/`.

Independent PySide6 supervisor for the **AI Job Market Intelligence** Django project. It does **not** import any code of
the project — it works through the runtime contract only:

| Contract item | Used for |
|---|---|
| `config/config.toml` (`runtime.python`, `runtime.app_dir`, ports, frontend, database) | which interpreter/project to run, ports |
| `run/state.json`, `run/<svc>.heartbeat`, `run/<svc>.stop`, `run/netpolicy.json` | PID tracking, worker health, graceful stop, offline state |
| `logs/*.log` | live log view |
| `data/jmi.sqlite3`, `data/backups/` | backup / restore / integrity (self-contained SQLite code) |
| `install.json` (`installer_cmd`, versions) | updates, rollback, uninstall via the independent installer |
| `GET /api/v1/health`, `GET /health` | service health (responder identity is verified) |

Because of this it keeps working when Django, the project's virtual environment or the database is broken.

## Run
```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"

# Installed system: config.toml was written by the installer — just start it
jmi-control

# Development checkout of the Django project: tell the Control Board where it is (once per data folder).
# Uses <project>/.venv, creates the database + reference data if missing, optional admin account.
jmi-control --project /home/ali/pysites/jobmarketintel --admin-user admin      # prompts for the password
jmi-control                                                                     # GUI → Start All → Open Application
# (or in the GUI: Settings → "Locate Django project…"; it is also offered automatically on first start)

# A specific data folder (e.g. the project's dev folder): prefix with JMI_HOME=/path/to/folder
jmi-control --headless status     # start | stop | restart | status (JSON) — for scripts and the installer
```
The Control Board never runs the project with its own Python: if no project is configured for the data folder it refuses
to start services and asks you to locate the project.

## Services
AI/NLP engine (`python -m ai_engine.server`), Django backend (`python -m waitress … backend.config.wsgi:application`),
background worker and job collector (`python -m backend.manage run_worker|run_collector`), React frontend (served by the
backend; Vite dev server in developer mode), database (integrity), Ollama (optional, external).

## Build a standalone executable
PyInstaller, one folder (no Python needed on the target machine). Build on the OS you are targeting: it does not cross-compile.
```bash
packaging/build_linux.sh          # → dist/jmi-control/jmi-control  and  dist/jmi-control-<ver>-linux-x86_64.tar.gz
```
```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1   # → dist\jmi-control\jmi-control.exe (+ .zip)
```
Ship the whole `dist/jmi-control/` folder, not just the executable. It accepts the same options as `jmi-control`
(`--project`, `--headless …`). It still runs the Django project with the project's own Python from `config.toml`.
Optional Windows icon: `packaging/jmi.ico`.

## Tests
`QT_QPA_PLATFORM=offscreen pytest`
# jmi_desktop_control
# jmi_desktop_control
# jmi_desktop_control
# jmi_desktop_control
