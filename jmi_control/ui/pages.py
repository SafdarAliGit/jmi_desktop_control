from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import __version__
from .. import dbtools as dbbackup
from ..contract import (app_dir, encrypt_str, get_paths, install_info, installer_command, load_config,
                        python_executable, update_config)
from ..dbtools import check as integrity_check
from ..dbtools import vacuum

from .theme import STATE_COLORS
from .workers import run_bg


def card() -> QFrame:
    f = QFrame()
    f.setProperty("class", "card")
    return f


def label(text, cls=None) -> QLabel:
    lab = QLabel(text)
    if cls:
        lab.setProperty("class", cls)
    lab.setWordWrap(True)
    return lab


def fmt_uptime(s):
    if not s:
        return "—"
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{sec:02d}"


def open_path(p: Path):
    p.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def manage(*args, timeout=600) -> subprocess.CompletedProcess:
    cfg = load_config()
    from ..supervisor.services import child_env
    return subprocess.run([python_executable(cfg), "-m", "backend.manage", *args],  # noqa: S603
                          capture_output=True, text=True, timeout=timeout, env=child_env(cfg), cwd=str(app_dir(cfg)))


class LogTail:
    """Incrementally read new lines from all JMI log files."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.offsets: dict[Path, int] = {}

    def read_new(self, service: str | None = None, initial_bytes=6000) -> list[tuple[str, str]]:
        out = []
        for f in sorted(self.dir.glob("*.log")):
            svc = f.stem.replace(".out", "")
            if service and svc != service:
                continue
            try:
                size = f.stat().st_size
            except OSError:
                continue
            off = self.offsets.get(f)
            if off is None or off > size:
                off = max(0, size - initial_bytes)
            if size == off:
                self.offsets[f] = off
                continue
            with open(f, "rb") as fh:
                fh.seek(off)
                chunk = fh.read(size - off).decode("utf-8", "replace")
            self.offsets[f] = size
            for line in chunk.splitlines()[-400:]:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    d = None
                if isinstance(d, dict):  # structured log record; plain output like "42" or "null" is also valid JSON
                    line = f"{str(d.get('ts', ''))[11:19]} {d.get('service', svc):<9} {d.get('level', ''):<7} {d.get('msg', '')}"
                else:
                    line = f"{time.strftime('%H:%M:%S')} {svc:<9} {'STDOUT':<7} {line}"
                out.append((svc, line))
        return out


class DashboardPage(QWidget):
    COLS = ["Service", "Status", "PID", "Uptime", "CPU %", "RAM MB", "Restarts", "Details", "Actions"]

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        self.overall = label("<b>Overall:</b> checking…")
        lay.addWidget(self.overall)
        self.install_warning = label("")
        self.install_warning.setStyleSheet("background:#fdecc8;border:1px solid #fab219;border-radius:6px;padding:8px;color:#3a2a00;")
        self.install_warning.setVisible(False)
        lay.addWidget(self.install_warning)
        grid = QGridLayout()
        self.tiles = {}
        for i, (k, t) in enumerate((("cpu", "CPU"), ("ram", "RAM"), ("db", "Database"), ("ai", "AI engine"))):
            c = card()
            v = QVBoxLayout(c)
            v.addWidget(label(t, "muted"))
            m = label("—", "big")
            v.addWidget(m)
            s = label("", "muted")
            v.addWidget(s)
            self.tiles[k] = (m, s)
            grid.addWidget(c, 0, i)
        lay.addLayout(grid)
        self.links = QLabel()
        self.links.setTextFormat(Qt.RichText)
        self.links.setOpenExternalLinks(True)
        self.links.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(self.links)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.table.setMinimumHeight(290)
        lay.addWidget(self.table)
        hl = QHBoxLayout()
        hl.addWidget(label("<b>Live log</b> (all services)"))
        hl.addStretch()
        self.pause = QCheckBox("Pause")
        hl.addWidget(self.pause)
        ob = QPushButton("Open logs folder")
        ob.clicked.connect(lambda: open_path(get_paths().logs))
        hl.addWidget(ob)
        lay.addLayout(hl)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(2000)
        lay.addWidget(self.log, 1)
        self.tail = LogTail(get_paths().logs)
        self._rows: dict[str, int] = {}

    def append_event(self, msg, error=False):
        self.log.appendPlainText(f"{time.strftime('%H:%M:%S')} control   {'ERROR' if error else 'INFO ':<7} {msg}")

    def _actions(self, name, st):
        # Fixed slot layout so buttons line up in the same columns on every row:
        # [ text slot (Open/Check) ][ ▶ ][ ■ ][ ⟳ ]  — empty slots are padded with spacers.
        TEXT_W, ICON_W, GAP = 64, 34, 4
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(4, 2, 4, 2)
        h.setSpacing(GAP)
        kind = st["kind"]

        def btn(text, tip, width, cb):
            x = QPushButton(text)
            x.setToolTip(tip)
            x.setFixedWidth(width)
            x.setStyleSheet("padding: 4px 0;")
            x.clicked.connect(cb)
            h.addWidget(x)

        def gap(width):
            h.addSpacing(width)

        def b(text, action, tip):
            btn(text, tip, ICON_W, lambda: self.win.service_action(name, action))

        # slot 1: text button
        if name in ("web", "frontend"):
            btn("Open", "Open the Django admin interface" if name == "web" else "Open the web app", TEXT_W,
                lambda: self.win.open_url("django_admin" if name == "web" else "frontend"))
        elif name == "database":
            btn("Check", "Quick database check", TEXT_W,
                lambda: self.win.pages["Backup / Restore"].run_check(full=False))
        else:
            gap(TEXT_W)

        # slots 2-4: icon buttons
        if name == "frontend":
            if load_config()["frontend"].get("dev_mode"):
                b("▶", "start", "Start Vite dev server")
                b("■", "stop", "Stop Vite dev server")
                gap(ICON_W)
            else:
                btn("Disable" if load_config()["frontend"].get("serve", True) else "Enable",
                    "Enable/disable serving the web UI (the API keeps running)", 3 * ICON_W + 2 * GAP,
                    self._toggle_frontend)
        elif name != "database" and kind in ("process", "external"):
            b("▶", "start", "Start")
            b("■", "stop", "Stop")
            b("⟳", "restart", "Restart")
        else:
            gap(3 * ICON_W + 2 * GAP)
        h.addStretch()
        return w

    def update_install_warning(self):
        info = install_info()
        if info.get("incomplete"):
            self.install_warning.setText(
                f"⚠ <b>The installation is incomplete</b> (version {info.get('installing_version', '?')} was interrupted). "
                "The running code may be outdated or broken. Close this window and run the JMI installer again to repair it "
                "— your data is kept.")
            self.install_warning.setVisible(True)
        else:
            self.install_warning.setVisible(False)

    def update_links(self, urls: dict, web_ok: bool, fe_ok: bool):
        def link(text, url, ok):
            return f"<a href='{url}'>{text}</a>" if ok else f"<span style='color:#a3a29c'>{text}</span>"
        self.links.setText("<b>Open in browser:</b> &nbsp; "
                           + link(f"Web app (React) — {urls['frontend']}", urls["frontend"], web_ok and fe_ok)
                           + " &nbsp;·&nbsp; " + link(f"Django admin — {urls['django_admin']}", urls["django_admin"], web_ok)
                           + " &nbsp;·&nbsp; " + link("API docs", urls["api_docs"], web_ok)
                           + " &nbsp;·&nbsp; " + link("Backend health", urls["api_health"], web_ok)
                           + " &nbsp;·&nbsp; " + link("NLP engine health", urls["nlp_health"], True)
                           + ("" if web_ok else " &nbsp; <span style='color:#75746f'>(start the backend to enable)</span>"))

    def _toggle_frontend(self):
        cur = load_config()["frontend"].get("serve", True)
        update_config({"frontend": {"serve": not cur}})
        self.win.notify(f"Web UI serving {'disabled' if cur else 'enabled'}")
        self._rows.clear()
        self.win.refresh()

    def update_status(self, st: dict, sysinfo: dict):
        self.update_install_warning()
        if not self.pause.isChecked():
            for _, line in self.tail.read_new():
                self.log.appendPlainText(line)
        names = list(st)
        if set(self._rows) != set(names):
            self.table.setRowCount(len(names))
            self._rows = {n: i for i, n in enumerate(names)}
            for n, i in self._rows.items():
                self.table.setCellWidget(i, 8, self._actions(n, st[n]))
        for n, s in st.items():
            i = self._rows[n]
            vals = [s["label"], s["state"], s["pid"] or "—", fmt_uptime(s["uptime"]),
                    f"{s['cpu']:.0f}" if s["cpu"] is not None else "—", f"{s['mem_mb']:.0f}" if s["mem_mb"] else "—",
                    s["restarts"], s["detail"] or ""]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if j == 1:
                    it.setForeground(QColor(STATE_COLORS.get(s["state"], "#333")))
                    it.setText(f"● {v}")
                self.table.setItem(i, j, it)
        self.table.resizeColumnsToContents()
        procs = [s for s in st.values() if s["kind"] == "process" and s["state"] != "disabled"]
        up = sum(1 for s in procs if s["state"] == "running")
        bad = [s["label"] for s in st.values() if s["state"] in ("failed", "crashed", "unhealthy", "problem")]
        colour = "#0ca30c" if up == len(procs) and not bad else ("#d03b3b" if bad else "#75746f")
        mode = "Online" if any(s["name"] == "collector" and s["state"] != "disabled" for s in st.values()) else "Offline"
        self.overall.setText(f"<b>Overall:</b> <span style='color:{colour}'>● {up}/{len(procs)} services running</span>"
                             f"{' — problems: ' + ', '.join(bad) if bad else ''} &nbsp;·&nbsp; Mode: {mode}")
        ram = sysinfo["ram"]
        jmi_mem = sum((s["mem_mb"] or 0) for s in st.values())
        self.tiles["cpu"][0].setText(f"{sysinfo['cpu']:.0f}%")
        self.tiles["cpu"][1].setText("system")
        self.tiles["ram"][0].setText(f"{ram['percent']:.0f}%")
        self.tiles["ram"][1].setText(f"JMI services: {jmi_mem:.0f} MB")
        db = st.get("database", {})
        self.tiles["db"][0].setText("OK" if db.get("health") else "Problem")
        self.tiles["db"][1].setText(db.get("detail", ""))
        ai = st.get("nlp", {})
        self.tiles["ai"][0].setText(ai.get("state", "—"))
        oll = st.get("ollama", {})
        self.tiles["ai"][1].setText(f"spaCy local · Ollama: {oll.get('state', 'n/a')}")


class LogsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        top = QHBoxLayout()
        top.addWidget(label("<span class='h1'>Logs</span>"))
        self.svc = QComboBox()
        self.svc.addItems(["web", "web.out", "nlp", "nlp.out", "worker", "worker.out", "collector", "collector.out", "control"])
        self.svc.currentTextChanged.connect(self.load)
        top.addWidget(self.svc)
        self.filter = QLineEdit(placeholderText="Filter (e.g. ERROR)")
        self.filter.textChanged.connect(self.load)
        top.addWidget(self.filter)
        rb = QPushButton("Refresh")
        rb.clicked.connect(self.load)
        top.addWidget(rb)
        ob = QPushButton("Open folder")
        ob.clicked.connect(lambda: open_path(get_paths().logs))
        top.addWidget(ob)
        db = QPushButton("Collect diagnostics…")
        db.setToolTip("Save a support bundle: logs, system check, versions and settings (passwords removed, no data)")
        db.clicked.connect(self.diagnostics)
        top.addWidget(db)
        lay.addLayout(top)
        self.text = QPlainTextEdit(readOnly=True)
        lay.addWidget(self.text, 1)

    def on_show(self):
        self.load()

    def diagnostics(self):
        base = installer_command()
        if not base:
            QMessageBox.warning(self, "Diagnostics", "install.json does not record an installer (development setup?).")
            return
        f, _ = QFileDialog.getSaveFileName(self, "Save diagnostics", str(Path.home() / f"jmi-diagnostics-{time.strftime('%Y%m%d')}.zip"),
                                           "Zip archive (*.zip)")
        if not f:
            return

        def work():
            r = subprocess.run(base + ["--diagnostics", f], capture_output=True, text=True, timeout=600)  # noqa: S603
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[-800:])
            return f
        run_bg(work, lock=False,
               on_done=lambda path: QMessageBox.information(self, "Diagnostics", f"Saved {path}\n\nIt contains logs and settings "
                                                            "(passwords removed) but none of your data. Send it to support."),
               on_error=lambda e: QMessageBox.warning(self, "Diagnostics", e.splitlines()[0]))

    def load(self):
        f = get_paths().logs / f"{self.svc.currentText()}.log"
        if not f.exists():
            self.text.setPlainText(f"(no log file yet: {f})")
            return
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - 400_000))
            lines = fh.read().decode("utf-8", "replace").splitlines()
        q = self.filter.text().lower()
        self.text.setPlainText("\n".join(line for line in lines[-3000:] if q in line.lower()))
        self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum())


class BackupPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.addWidget(label("<span class='h1'>Backup / Restore</span>"))
        lay.addWidget(label("Backups are consistent snapshots (SQLite online backup API) verified with a checksum and a full "
                            "integrity check. Restoring stops all services, keeps a safety copy of the current database, "
                            "applies any pending migrations and restarts services.", "muted"))
        row = QHBoxLayout()
        for text, slot in (("Create backup", self.create), ("Restore selected…", self.restore), ("Restore from file…", self.restore_file),
                           ("Verify selected", self.verify), ("Full integrity check", lambda: self.run_check(True)),
                           ("Compact (VACUUM)", self.compact), ("Export data (JSON)…", self.export_json),
                           ("Import data (JSON)…", self.import_json), ("Open folder", lambda: open_path(get_paths().backups))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Created", "Size", "App version", "Jobs"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        self.out = label("", "muted")
        lay.addWidget(self.out)

    def on_show(self):
        self.reload()

    def reload(self):
        items = dbbackup.list_backups(get_paths().backups)
        self.items = items
        self.table.setRowCount(len(items))
        for i, b in enumerate(items):
            m = b["manifest"]
            for j, v in enumerate([b["name"], m.get("created", ""), f"{b['size'] / 1e6:.1f} MB", m.get("app_version", ""),
                                   (m.get("counts") or {}).get("jobs_job", "")]):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))

    def _sqlite_only(self) -> bool:
        if load_config()["database"].get("engine") != "sqlite":
            QMessageBox.information(self, "PostgreSQL", "For PostgreSQL use 'Create backup' (pg_dump) and restore with pg_restore; "
                                    "see documentation/admin-guide.md.")
            return False
        return True

    def _done(self, msg, err=False):
        self.out.setText(msg)
        self.win.notify(msg, err)
        self.reload()

    def create(self):
        cfg = load_config()
        if cfg["database"].get("engine") == "sqlite":
            run_bg(dbbackup.backup, get_paths().db_file, get_paths().backups, "manual",
                   on_done=lambda p: self._done(f"Backup created: {Path(p).name}"), on_error=lambda e: self._done(f"Backup failed: {e.splitlines()[0]}", True), lock=False)
        else:
            run_bg(manage, "jmi_backup", on_done=lambda r: self._done(r.stdout.strip() or r.stderr[-300:], r.returncode != 0), lock=False)

    def selected(self):
        rows = {i.row() for i in self.table.selectedIndexes()}
        return [self.items[r]["path"] for r in rows] if rows else []

    def verify(self):
        for p in self.selected():
            r = dbbackup.verify(Path(p))
            self._done(f"{Path(p).name}: {'OK' if r['ok'] else 'FAILED — ' + '; '.join(r['messages'][:3])}", not r["ok"])

    def restore(self):
        sel = self.selected()
        if not sel:
            QMessageBox.information(self, "Restore", "Select a backup first.")
            return
        self._restore(Path(sel[0]))

    def restore_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose backup", str(get_paths().backups), "JMI backup (*.zip)")
        if f:
            self._restore(Path(f))

    def _restore(self, path: Path):
        if not self._sqlite_only():
            return
        v = dbbackup.verify(path)
        if not v["ok"]:
            QMessageBox.critical(self, "Restore", f"Backup failed verification: {v['messages']}")
            return
        m = v["manifest"]
        if QMessageBox.question(self, "Restore database", f"Restore {path.name} (created {m.get('created')}, app {m.get('app_version')})?\n\n"
                                "All services will be stopped. The current database is saved as a safety backup first.") != QMessageBox.Yes:
            return
        sup = self.win.sup
        was = sup.running_services()

        def work():
            sup.stop_all()
            res = dbbackup.restore(path, get_paths().db_file, get_paths().backups)
            mig = manage("migrate", "--noinput")
            if was:
                sup.start_all()
            return res, mig

        def done(r):
            res, mig = r
            ok = mig.returncode == 0
            self._done(f"Restored {path.name}. Safety backup: {Path(res['safety_backup']).name if res['safety_backup'] else 'n/a'}. "
                       f"Migrations: {'OK' if ok else 'FAILED ' + mig.stderr[-300:]}", not ok)
        run_bg(work, on_done=done, on_error=lambda e: self._done(f"Restore failed: {e.splitlines()[0]}", True))

    def run_check(self, full=False):
        if load_config()["database"].get("engine") != "sqlite":
            self._done("Integrity check applies to SQLite; PostgreSQL manages its own consistency.")
            return
        run_bg(integrity_check, get_paths().db_file, full, lock=False,
               on_done=lambda r: self._done(f"Integrity ({'full' if full else 'quick'}): {'OK' if r['ok'] else '; '.join(r['messages'][:5])}", not r["ok"]))

    def compact(self):
        if not self._sqlite_only():
            return
        if QMessageBox.question(self, "Compact database", "Compacting needs exclusive access; services will be stopped and restarted. Continue?") != QMessageBox.Yes:
            return
        sup = self.win.sup
        def work():
            was = sup.running_services()
            sup.stop_all()
            before = get_paths().db_file.stat().st_size
            vacuum(get_paths().db_file)
            after = get_paths().db_file.stat().st_size
            if was:
                sup.start_all()
            return before, after
        run_bg(work, on_done=lambda r: self._done(f"Compacted: {r[0] / 1e6:.1f} MB → {r[1] / 1e6:.1f} MB"))

    def export_json(self):
        f, _ = QFileDialog.getSaveFileName(self, "Export data", str(Path.home() / "jmi-export.json"), "JSON (*.json)")
        if f:
            run_bg(manage, "dumpdata", "--natural-foreign", "--exclude", "contenttypes", "--exclude", "auth.permission",
                   "--exclude", "sessions", "-o", f, lock=False,
                   on_done=lambda r: self._done(f"Exported to {f}" if r.returncode == 0 else f"Export failed: {r.stderr[-300:]}", r.returncode != 0))

    def import_json(self):
        f, _ = QFileDialog.getOpenFileName(self, "Import data", str(Path.home()), "JSON (*.json)")
        if f and QMessageBox.question(self, "Import data", "Load this export into the current (empty) database? Use this to move from "
                                      "SQLite to PostgreSQL.") == QMessageBox.Yes:
            run_bg(manage, "loaddata", f, lock=False,
                   on_done=lambda r: self._done("Import complete" if r.returncode == 0 else f"Import failed: {r.stderr[-300:]}", r.returncode != 0))


class SettingsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.addWidget(label("<span class='h1'>Settings</span>"))
        lay.addWidget(label("Machine-level settings stored in config.toml. Application settings (online mode, providers) are "
                            "in the web application → Settings.", "muted"))
        proj = QHBoxLayout()
        self.project_label = label("", "muted")
        proj.addWidget(QLabel("<b>Django project:</b>"))
        proj.addWidget(self.project_label, 1)
        lb = QPushButton("Locate Django project…")
        lb.clicked.connect(self.locate_project)
        proj.addWidget(lb)
        lay.addLayout(proj)
        form = QFormLayout()
        self.web_port = QSpinBox(maximum=65535, minimum=1024)
        self.nlp_port = QSpinBox(maximum=65535, minimum=1024)
        self.lan = QCheckBox("Allow access from other computers on the network (not recommended without HTTPS)")
        self.serve = QCheckBox("Serve the web UI")
        self.dev = QCheckBox("Developer mode: run the React frontend on its own Vite dev server (port 5173; needs Node.js "
                             "and a source checkout)")
        self.nlp_mode = QComboBox()
        self.nlp_mode.addItems(["service", "inprocess"])
        self.auto = QCheckBox("Automatically restart crashed services")
        self.on_close = QComboBox()
        self.on_close.addItems(["ask", "keep", "stop"])
        self.engine = QComboBox()
        self.engine.addItems(["sqlite", "postgresql"])
        self.pg = {k: QLineEdit() for k in ("pg_host", "pg_port", "pg_name", "pg_user")}
        self.pg_pass = QLineEdit(echoMode=QLineEdit.Password, placeholderText="unchanged")
        self.ollama = QLineEdit(placeholderText="auto-detect on PATH")
        for k, w in (("Web port (Django)", self.web_port), ("", label(
                "One Django server on this port serves everything: the React web app at <b>/</b>, the Django admin at "
                "<b>/admin/</b> and the REST API at <b>/api/v1/</b>. The frontend has its own port only in developer mode "
                "(Vite dev server, see below).", "muted")), ("NLP engine port", self.nlp_port), ("", self.lan), ("", self.serve), ("", self.dev),
                     ("NLP mode", self.nlp_mode), ("", self.auto), ("When closing the Control Board", self.on_close),
                     ("Database engine", self.engine), ("PostgreSQL host", self.pg["pg_host"]), ("PostgreSQL port", self.pg["pg_port"]),
                     ("PostgreSQL database", self.pg["pg_name"]), ("PostgreSQL user", self.pg["pg_user"]),
                     ("PostgreSQL password", self.pg_pass), ("Ollama executable", self.ollama)):
            form.addRow(k, w)
        lay.addLayout(form)
        row = QHBoxLayout()
        sb = QPushButton("Save && restart services")
        sb.setProperty("class", "primary")
        sb.clicked.connect(self.save)
        row.addWidget(sb)
        tb = QPushButton("Test PostgreSQL connection")
        tb.clicked.connect(self.test_pg)
        row.addWidget(tb)
        for t, p in (("Open data folder", lambda: get_paths().data), ("Open config folder", lambda: get_paths().config)):
            b = QPushButton(t)
            b.clicked.connect(lambda _=False, p=p: open_path(p()))
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.msg = label("", "muted")
        lay.addWidget(self.msg)
        lay.addStretch()

    def locate_project(self) -> bool:
        from ..contract import ProjectNotConfigured, configure_project
        d = QFileDialog.getExistingDirectory(self, "Select the JMI Django project folder (contains backend/manage.py)",
                                             str(Path.home()))
        if not d:
            return False
        try:
            res = configure_project(d)
        except ProjectNotConfigured as exc:
            if "no virtual environment" in str(exc):
                py, _ = QFileDialog.getOpenFileName(self, "Select the project's Python interpreter", d)
                if not py:
                    return False
                try:
                    res = configure_project(d, py)
                except ProjectNotConfigured as exc2:
                    QMessageBox.critical(self, "Django project", str(exc2))
                    return False
            else:
                QMessageBox.critical(self, "Django project", str(exc))
                return False
        extra = f"\nDatabase initialised: {res['initialized']}" if res.get("initialized") else ""
        QMessageBox.information(self, "Django project", f"Configured.\n\nProject: {res['app_dir']}\nPython: {res['python']}\n{res['detail']}{extra}")
        self.ask_admin_if_needed()
        self.win.sup._checked_for = None
        self.on_show()
        return True

    def ask_admin_if_needed(self):
        from PySide6.QtWidgets import QInputDialog

        from ..contract import create_admin, has_users
        if has_users():
            return
        user, ok = QInputDialog.getText(self, "Administrator account", "No user exists yet. Administrator username:", text="admin")
        if not ok or not user.strip():
            return
        while True:
            pw, ok = QInputDialog.getText(self, "Administrator account", f"Password for {user} (min. 8 characters):", QLineEdit.Password)
            if not ok:
                return
            done, msg = create_admin(user.strip(), pw)
            if done:
                QMessageBox.information(self, "Administrator account", msg)
                return
            QMessageBox.warning(self, "Administrator account", msg)

    def on_show(self):
        ok, txt = self.win.sup.project_status()
        self.project_label.setText(txt if ok else f"<span style='color:#d03b3b'>not configured</span> — {txt}")
        c = load_config()
        self.web_port.setValue(c["server"]["web_port"])
        self.nlp_port.setValue(c["server"]["nlp_port"])
        self.lan.setChecked(c["server"].get("allow_lan", False))
        self.serve.setChecked(c["frontend"].get("serve", True))
        self.dev.setChecked(c["frontend"].get("dev_mode", False))
        self.nlp_mode.setCurrentText(c["nlp"].get("mode", "service"))
        self.auto.setChecked(c["desktop"].get("auto_restart", True))
        self.on_close.setCurrentText(c["desktop"].get("on_close", "ask"))
        self.engine.setCurrentText(c["database"].get("engine", "sqlite"))
        for k, w in self.pg.items():
            w.setText(str(c["database"].get(k, "")))
        self.ollama.setText(c.get("ollama", {}).get("executable", ""))

    def _pg_cfg(self):
        d = {k: w.text().strip() for k, w in self.pg.items()}
        d["pg_port"] = int(d["pg_port"] or 5432)
        return d

    def test_pg(self):
        try:
            import psycopg
        except ImportError:
            self.msg.setText("PostgreSQL driver (psycopg) is not installed in this environment.")
            return
        d = self._pg_cfg()
        from ..contract import decrypt_str
        pw = self.pg_pass.text() or decrypt_str(load_config()["database"].get("pg_password_encrypted", ""))
        try:
            with psycopg.connect(host=d["pg_host"], port=d["pg_port"], dbname=d["pg_name"], user=d["pg_user"], password=pw, connect_timeout=5) as con:
                v = con.execute("SELECT version()").fetchone()[0]
            self.msg.setText(f"Connected: {v[:80]}")
        except Exception as exc:  # noqa: BLE001
            self.msg.setText(f"Connection failed: {exc}")

    def save(self):
        if self.web_port.value() == self.nlp_port.value():
            self.msg.setText("Web and NLP ports must differ.")
            return
        if self.lan.isChecked() and QMessageBox.warning(self, "Network access", "Other computers on your network will be able to reach the "
                                                        "login page over plain HTTP. Continue?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            self.lan.setChecked(False)
        changes = {"server": {"web_port": self.web_port.value(), "nlp_port": self.nlp_port.value(), "allow_lan": self.lan.isChecked()},
                   "frontend": {"serve": self.serve.isChecked(), "dev_mode": self.dev.isChecked()},
                   "nlp": {"mode": self.nlp_mode.currentText()},
                   "desktop": {"auto_restart": self.auto.isChecked(), "on_close": self.on_close.currentText()},
                   "database": {"engine": self.engine.currentText(), **self._pg_cfg()},
                   "ollama": {"executable": self.ollama.text().strip()}}
        if self.pg_pass.text():
            changes["database"]["pg_password_encrypted"] = encrypt_str(self.pg_pass.text())
        engine_changed = load_config()["database"].get("engine") != self.engine.currentText()
        sup = self.win.sup

        def work():
            was = sup.running_services()
            sup.stop_all()
            update_config(changes)
            mig = manage("migrate", "--noinput") if engine_changed or self.engine.currentText() == "postgresql" else None
            if mig is not None and mig.returncode == 0:
                manage("seed_reference")
            if was:
                sup.start_all()
            return mig

        def done(mig):
            if mig is not None and mig.returncode != 0:
                self.msg.setText(f"Saved, but migrations failed: {mig.stderr[-400:]}")
            else:
                self.msg.setText("Saved. Services restarted with the new settings.")
            self.win.pages["Dashboard"]._rows.clear()
        run_bg(work, on_done=done, on_error=lambda e: self.msg.setText(e.splitlines()[0]))


class UpdatesPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.addWidget(label("<span class='h1'>Updates</span>"))
        info = install_info()
        lay.addWidget(label(f"Application version: <b>{info.get('current_version', 'unknown (not installed by the JMI installer)')}</b>"
                            f" · previous: {info.get('previous_version') or '—'} · Control Board {__version__}"))
        lay.addWidget(label("Updates are installed from an update package (the regular installer of a newer version). The installer "
                            "backs up the database, installs the new version side by side, runs migrations on a copy and only then "
                            "switches over — if anything fails it rolls back automatically. No internet connection is required.", "muted"))
        b = QPushButton("Install update package…")
        b.setProperty("class", "primary")
        b.clicked.connect(self.install)
        lay.addWidget(b, alignment=Qt.AlignLeft)
        rb = QPushButton("Roll back to the previous version…")
        rb.clicked.connect(self.rollback)
        lay.addWidget(rb, alignment=Qt.AlignLeft)
        self.msg = label("", "muted")
        lay.addWidget(self.msg)
        lay.addStretch()

    def _installer(self) -> list[str] | None:
        cmd = installer_command()
        if not cmd:
            QMessageBox.warning(self, "Installer not found",
                                "install.json does not record an installer (development setup?). Run the JMI installer manually.")
        return cmd

    def install(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose update package", str(Path.home()),
                                           "JMI installer or payload (*.exe *.AppImage *.zip *.tar.gz);;All files (*)")
        if not f:
            return
        p = Path(f)
        from ..package_verify import verify_package
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            status, msg = verify_package(p)
        finally:
            QApplication.restoreOverrideCursor()
        if status == "mismatch":
            QMessageBox.critical(self, "Update package rejected", msg)
            return
        if status == "unverified" and QMessageBox.warning(
                self, "Unverified update package", msg + "\n\nOnly continue if you got this file from a trusted source. "
                "Install it anyway?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if QMessageBox.question(self, "Update", f"Package {msg}.\nServices will be stopped while the update runs. "
                                "Continue?") != QMessageBox.Yes:
            return
        if p.suffix == ".zip" or p.name.endswith(".tar.gz"):
            base = self._installer()
            if not base:
                return
            cmd = base + ["--upgrade", "--payload", str(p)]
        else:  # a newer installer executable carries its own payload
            if sys.platform != "win32":
                os.chmod(p, 0o755)
            cmd = [str(p), "--upgrade"]
        self.win.sup.stop_all()
        subprocess.Popen(cmd)  # noqa: S603 - user-selected / recorded installer
        self.msg.setText("Update installer launched. This Control Board will close.")
        self.win._quitting = True
        self.win.close()

    def rollback(self):
        base = self._installer()
        if not base or QMessageBox.question(self, "Rollback", "Switch back to the previously installed version and restore its "
                                            "pre-upgrade database backup?") != QMessageBox.Yes:
            return
        self.win.sup.stop_all()
        r = subprocess.run(base + ["--rollback", "--headless"], capture_output=True, text=True)  # noqa: S603
        self.msg.setText((r.stdout + r.stderr)[-600:] or "done")


class UninstallPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.addWidget(label("<span class='h1'>Uninstall</span>"))
        lay.addWidget(label("Removes the application, its Python runtime, virtual environment and shortcuts. You can keep your "
                            "database, imports, reports and backups (default), export them first, or delete everything.", "muted"))
        self.keep = QCheckBox("Keep my data and backups")
        self.keep.setChecked(True)
        lay.addWidget(self.keep)
        b = QPushButton("Uninstall…")
        b.setProperty("class", "danger")
        b.clicked.connect(self.uninstall)
        lay.addWidget(b, alignment=Qt.AlignLeft)
        lay.addStretch()

    def uninstall(self):
        if QMessageBox.warning(self, "Uninstall", "Stop all services and uninstall the application?",
                               QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        self.win.sup.stop_all()
        root = get_paths().root
        unins = sorted(root.glob("unins*.exe"))
        if sys.platform == "win32" and unins:
            subprocess.Popen([str(unins[0])])  # noqa: S603 - Inno Setup uninstaller
        else:
            base = installer_command()
            if not base:
                QMessageBox.warning(self, "Installer not found", "install.json does not record an installer; run it manually.")
                return
            args = base + ["--uninstall"] + ([] if self.keep.isChecked() else ["--delete-data"])
            subprocess.Popen(args)  # noqa: S603
        self.win._quitting = True
        self.win.close()
