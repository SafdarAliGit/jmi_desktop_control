from __future__ import annotations

import time
import webbrowser

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QListWidget, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QRadioButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

from .. import __version__
from ..contract import APP_DISPLAY_NAME, load_config, update_config

from ..supervisor import Supervisor
from .pages import BackupPage, DashboardPage, LogsPage, SettingsPage, UninstallPage, UpdatesPage
from .theme import QSS
from .workers import run_bg


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#2a78d6"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, 64, 64, 14, 14)
    p.setBrush(QColor("white"))
    for i, h in enumerate((22, 36, 16, 30)):
        p.drawRoundedRect(12 + i * 11, 50 - h, 7, h, 3, 3)
    p.end()
    return QIcon(pm)


class CloseDialog(QDialog):
    def __init__(self, parent, running: list[str]):
        super().__init__(parent)
        self.setWindowTitle("Exit Control Board")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"{len(running)} service(s) are still running: {', '.join(running)}"))
        self.keep = QRadioButton("Keep services running in the background")
        self.stop = QRadioButton("Stop all services and exit")
        self.keep.setChecked(True)
        lay.addWidget(self.keep)
        lay.addWidget(self.stop)
        self.remember = QCheckBox("Remember my choice")
        lay.addWidget(self.remember)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Exit")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class MainWindow(QMainWindow):
    def __init__(self, start_all: bool = False, supervisor: Supervisor | None = None, poll_ms: int = 2000,
                 prompt_project: bool = True):
        super().__init__()
        self.sup = supervisor or Supervisor()
        self.setWindowTitle(f"JMI Control Board — {APP_DISPLAY_NAME} v{__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1200, 780)
        self.setStyleSheet(QSS)
        self._polling = False
        self._quitting = False
        self.statuses: dict = {}

        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        bar = QFrame()
        bar.setStyleSheet("background:#fcfcfb;border-bottom:1px solid #e2e1dc;")
        bl = QHBoxLayout(bar)
        title = QLabel(f"<b>JMI Control Board</b> <span style='color:#75746f'>v{__version__}</span>")
        bl.addWidget(title)
        bl.addStretch()
        self.btn_start = self._btn("▶ Start All", self.start_all, "primary")
        self.btn_stop = self._btn("■ Stop All", self.stop_all)
        self.btn_restart = self._btn("⟳ Restart All", self.restart_all)
        self.btn_open = self._btn("🌐 Open Web App", self.open_app, "primary")
        self.btn_open.setToolTip("Open the React frontend (the application) in your browser")
        self.btn_admin = self._btn("🛠 Open Django Admin", self.open_admin)
        self.btn_admin.setToolTip("Open the Django administration interface (/admin/, staff users)")
        self.btn_api = self._btn("⚙ API Docs", self.open_api)
        self.btn_api.setToolTip("Open the Django backend's interactive REST API documentation (/api/v1/docs)")
        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_open, self.btn_admin, self.btn_api):
            bl.addWidget(b)
        outer.addWidget(bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        self.nav = QListWidget(objectName="nav")
        self.nav.setFixedWidth(190)
        self.stack = QStackedWidget()
        self.pages = {
            "Dashboard": DashboardPage(self), "Logs": LogsPage(self), "Backup / Restore": BackupPage(self),
            "Settings": SettingsPage(self), "Updates": UpdatesPage(self), "Uninstall": UninstallPage(self),
        }
        for name, page in self.pages.items():
            self.nav.addItem(name)
            self.stack.addWidget(page)
        self.nav.addItem("Exit")
        self.nav.currentRowChanged.connect(self._nav)
        self.nav.setCurrentRow(0)
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.statusBar().showMessage("Ready")

        self._menus()
        self._tray()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(poll_ms)
        psutil.cpu_percent(interval=None)
        QTimer.singleShot(100, self.refresh)
        if start_all:
            QTimer.singleShot(300, self.start_all)
        if prompt_project:
            QTimer.singleShot(200, self.ensure_project)

    def ensure_project(self) -> bool:
        """If no Django project is configured for this data folder, ask the user to locate it."""
        from ..contract import get_paths, is_configured
        if is_configured():
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Django project not configured")
        box.setText("This Control Board does not know where the JMI Django project is.")
        box.setInformativeText(f"Data folder: {get_paths().root}\n\nIf you installed JMI with the installer, start the Control "
                               "Board from its shortcut instead. For a development checkout, locate the project folder "
                               "(the one containing backend/manage.py and .venv).")
        locate = box.addButton("Locate Django project…", QMessageBox.AcceptRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is locate:
            return self.pages["Settings"].locate_project()
        return False

    # ---------------------------------------------------------------- helpers
    def _btn(self, text, slot, cls=None):
        b = QPushButton(text)
        if cls:
            b.setProperty("class", cls)
        b.clicked.connect(slot)
        return b

    def _nav(self, row):
        if row == self.nav.count() - 1:
            self.nav.setCurrentRow(self.stack.currentIndex())
            self.close()
            return
        self.stack.setCurrentIndex(row)
        page = self.stack.currentWidget()
        if hasattr(page, "on_show"):
            page.on_show()

    def _menus(self):
        hm = self.menuBar().addMenu("&Help")
        a = QAction("Run services &manually…", self)
        a.triggered.connect(self.show_manual_help)
        hm.addAction(a)
        hm.addSeparator()
        a = QAction("&About JMI Control Board", self)
        a.triggered.connect(lambda: QMessageBox.about(
            self, "About JMI Control Board", f"<b>JMI Control Board</b> v{__version__}<br>{APP_DISPLAY_NAME}"))
        hm.addAction(a)

    def show_manual_help(self):
        from .help import ManualRunDialog
        ManualRunDialog(self).exec()

    def _tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        m = QMenu()
        for text, slot in (("Show Control Board", self.showNormal), ("Open Web App", self.open_app), ("Open Django Admin", self.open_admin), ("Open API Docs", self.open_api),
                           ("Start All", self.start_all), ("Stop All", self.stop_all), ("Exit", self.close)):
            a = QAction(text, m)
            a.triggered.connect(slot)
            m.addAction(a)
        self.tray.setContextMenu(m)
        self.tray.setToolTip("JMI Control Board")
        self.tray.show()

    def notify(self, msg: str, error: bool = False):
        self.statusBar().showMessage(msg, 10000)
        self.pages["Dashboard"].append_event(msg, error)
        if self.tray and error:
            self.tray.showMessage("JMI", msg, QSystemTrayIcon.Warning, 5000)

    # ---------------------------------------------------------------- polling
    def refresh(self):
        if self._polling:
            return
        self._polling = True

        def work():
            events = self.sup.poll()
            st = {n: self.sup.status(n) for n in self.sup.specs}
            return events, st, {"cpu": psutil.cpu_percent(interval=None), "ram": psutil.virtual_memory()._asdict()}

        run_bg(work, on_done=self._on_poll, on_error=self._on_poll_error)

    def _on_poll(self, res):
        self._polling = False
        events, st, sysinfo = res
        self.statuses = st
        for e in events:
            self.notify(e, error="unexpectedly" in e or "giving up" in e)
        self.pages["Dashboard"].update_status(st, sysinfo)
        web_ok = st.get("web", {}).get("state") == "running"
        fe = st.get("frontend", {})
        fe_ok = fe.get("state") in ("ok", "running")
        self.btn_open.setEnabled(web_ok and fe_ok)
        self.btn_api.setEnabled(web_ok)
        self.btn_admin.setEnabled(web_ok)
        self.pages["Dashboard"].update_links(self.urls(), web_ok, fe_ok)

    def _on_poll_error(self, err):
        self._polling = False
        self.statusBar().showMessage(f"Status check failed: {err.splitlines()[0]}", 8000)

    # ---------------------------------------------------------------- actions
    def service_action(self, name: str, action: str):
        fn = {"start": self.sup.start, "stop": self.sup.stop, "restart": self.sup.restart}[action]
        if action == "start":
            self.sup.reset_failure(name)
        self.statusBar().showMessage(f"{action.title()}ing {name}…")
        run_bg(fn, name, on_done=lambda r: (self.notify(f"{name}: {r[1]}", not r[0]), self.refresh()),
               on_error=lambda e: self.notify(f"{name}: {e.splitlines()[0]}", True))

    def start_all(self):
        if not self.ensure_project():
            return
        self.statusBar().showMessage("Starting all services…")
        run_bg(self.sup.start_all, on_done=self._report, on_error=lambda e: self.notify(e.splitlines()[0], True))

    def stop_all(self):
        self.statusBar().showMessage("Stopping all services…")
        run_bg(self.sup.stop_all, on_done=self._report, on_error=lambda e: self.notify(e.splitlines()[0], True))

    def restart_all(self):
        def work():
            self.sup.stop_all()
            return self.sup.start_all()
        run_bg(work, on_done=self._report)

    def _report(self, res: dict):
        for name, (ok, msg) in res.items():
            self.notify(f"{name}: {msg}", not ok and "offline" not in msg.lower())
        self.refresh()

    @staticmethod
    def urls() -> dict:
        cfg = load_config()
        web = f"http://127.0.0.1:{cfg['server']['web_port']}"
        dev = cfg["frontend"].get("dev_mode")
        return {"frontend": f"http://127.0.0.1:{cfg['frontend']['dev_port']}/" if dev else f"{web}/",
                "django_admin": f"{web}/admin/", "api_docs": f"{web}/api/v1/docs", "api_health": f"{web}/api/v1/health",
                "nlp_health": f"http://127.0.0.1:{cfg['server']['nlp_port']}/health"}

    def open_url(self, key: str):
        url = self.urls()[key]
        webbrowser.open(url)
        self.statusBar().showMessage(f"Opened {url}", 5000)

    def open_app(self):
        self.open_url("frontend")

    def open_api(self):
        self.open_url("api_docs")

    def open_admin(self):
        self.open_url("django_admin")

    # ---------------------------------------------------------------- close
    def closeEvent(self, event):
        if self._quitting:
            event.accept()
            return
        running = [n for n in self.sup.specs if self.sup.is_running(n)]
        choice = load_config()["desktop"].get("on_close", "ask")
        if running and choice == "ask":
            dlg = CloseDialog(self, running)
            if dlg.exec() != QDialog.Accepted:
                event.ignore()
                return
            choice = "stop" if dlg.stop.isChecked() else "keep"
            if dlg.remember.isChecked():
                update_config({"desktop": {"on_close": choice}})
        if running and choice == "stop":
            self.statusBar().showMessage("Stopping services…")
            self.sup.stop_all()
        self._quitting = True
        self.timer.stop()
        if self.tray:
            self.tray.hide()
        event.accept()
        from PySide6.QtWidgets import QApplication
        QApplication.instance().quit()
