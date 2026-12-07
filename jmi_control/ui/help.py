"""Help → "Run services manually": the exact commands the supervisor uses, built from the live config."""
from __future__ import annotations

import html
import os
import shlex
import sys

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from ..contract import ProjectNotConfigured, app_dir, get_paths, load_config
from ..supervisor.manager import START_ORDER
from ..supervisor.services import default_specs

WIN = sys.platform == "win32"


def _q(arg) -> str:
    arg = str(arg)
    if WIN:
        safe = arg and all(c.isalnum() or c in r"-_.:/\=" for c in arg)
        return arg if safe else "'" + arg.replace("'", "''") + "'"
    return shlex.quote(arg)


def _cmd(parts) -> str:
    s = " ".join(_q(p) for p in parts)
    return ("& " + s) if WIN else s  # PowerShell needs & to run a (possibly quoted) executable path


def _cd(d) -> str:
    return f"Set-Location {_q(d)}" if WIN else f"cd {_q(d)}"


def _setenv(name, value) -> str:
    return f"$env:{name} = {_q(value)}" if WIN else f"export {name}={_q(value)}"


def manual_guide() -> list[tuple[str, str]]:
    """Guide as (kind, text) blocks; kind is 'h' (heading), 'p' (prose) or 'code'."""
    cfg, paths, specs = load_config(), get_paths(), default_specs()
    g: list[tuple[str, str]] = [
        ("h", f"Running the JMI services manually ({'PowerShell' if WIN else 'bash'})"),
        ("p", "Use this when the Control Board cannot start a service, or to watch its output directly. "
              "Stop the service in the Control Board first so its port is free. Open one terminal per service, "
              "run the setup block in it, then the service command. Press Ctrl+C to stop a service."),
    ]
    try:
        root = str(app_dir(cfg))
    except ProjectNotConfigured as exc:
        return g + [("h", "Project not configured"), ("p", str(exc))]

    py_path = f'$env:PYTHONPATH = "{root};$env:PYTHONPATH"' if WIN else f'export PYTHONPATH="{root}${{PYTHONPATH:+:$PYTHONPATH}}"'
    setup = [_cd(root), py_path, _setenv("DJANGO_SETTINGS_MODULE", "backend.config.settings.prod"), _setenv("PYTHONUNBUFFERED", "1")]
    if WIN:
        setup.append(_setenv("PYTHONIOENCODING", "utf-8"))
    if os.environ.get("JMI_HOME"):
        setup.append(_setenv("JMI_HOME", os.environ["JMI_HOME"]))
    g += [("h", "1. Setup (in every terminal)"), ("code", "\n".join(setup))]

    step = 2
    for name in [n for n in START_ORDER if n in specs] + ["frontend", "ollama"]:
        spec = specs[name]
        if name == "frontend" and not cfg["frontend"].get("dev_mode"):
            g += [("h", f"{step}. {spec.label}"),
                  ("p", "Served by the Django backend from the built files, so there is nothing to start. "
                        "To run the Vite dev server instead, turn on dev mode in Settings.")]
            step += 1
            continue
        g.append(("h", f"{step}. {spec.label}" + (" (Vite dev server)" if name == "frontend" else "")
                  + (" — optional" if not spec.auto_start and "optional" not in spec.label.lower() and name != "frontend" else "")))
        en, why = spec.enabled(cfg, paths)
        if not en and why:
            g.append(("p", f"Currently: {why}"))
        try:
            lines = ([_cd(spec.cwd(cfg))] if spec.cwd else []) + [_cmd(spec.command(cfg, paths))]
        except ProjectNotConfigured as exc:
            g.append(("p", str(exc)))
            step += 1
            continue
        port = spec.port(cfg)
        if port:
            lines.append(f"# listens on port {port}")
        if spec.stop_file:
            stop = paths.run / f"{name}.stop"
            lines.append("# graceful stop, from another terminal: "
                         + (f"Set-Content {_q(stop)} 1" if WIN else f"touch {_q(stop)}"))
        g.append(("code", "\n".join(lines)))
        step += 1

    srv = cfg["server"]
    py = specs["web"].command(cfg, paths)[0]
    g += [("h", "Database migrations (after updating the code)"),
          ("code", _cmd([py, "-m", "backend.manage", "migrate", "--noinput"])),
          ("h", "Check that it works"),
          ("code", f"Backend:     http://127.0.0.1:{srv['web_port']}/api/v1/health\n"
                   f"NLP engine:  http://127.0.0.1:{srv['nlp_port']}/health\n"
                   f"Web app:     http://127.0.0.1:{srv['web_port']}/\n"
                   f"Admin:       http://127.0.0.1:{srv['web_port']}/admin/"),
          ("h", "Without the GUI"),
          ("p", "The Control Board can also start and stop everything from a terminal:"),
          ("code", "jmi-control --headless start      # also: stop, restart, status"),
          ("p", f"Service logs written by the Control Board: {paths.logs}")]
    return g


def guide_text(g) -> str:
    return "\n\n".join(("## " + t) if k == "h" else t for k, t in g)


def guide_html(g) -> str:
    out = []
    for k, t in g:
        t = html.escape(t)
        if k == "h":
            out.append(f"<h3 style='margin:14px 0 4px'>{t}</h3>")
        elif k == "p":
            out.append(f"<p style='color:#3d3c38'>{t}</p>")
        else:
            out.append("<pre style='background:#f3f2ef;padding:8px;white-space:pre-wrap;'>" + t + "</pre>")
    return "".join(out)


class ManualRunDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Run services manually")
        self.resize(860, 680)
        g = manual_guide()
        self.text = guide_text(g)
        lay = QVBoxLayout(self)
        view = QTextBrowser()
        view.setHtml(guide_html(g))
        lay.addWidget(view)
        row = QHBoxLayout()
        row.addWidget(QLabel("<span style='color:#75746f'>Commands reflect your current Settings (ports, Python, project folder).</span>"))
        row.addStretch()
        cp = QPushButton("Copy all")
        cp.clicked.connect(lambda: (QGuiApplication.clipboard().setText(self.text), cp.setText("Copied ✓")))
        row.addWidget(cp)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)
