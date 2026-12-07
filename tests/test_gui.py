import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


@pytest.mark.qt
def test_main_window_smoke(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_control.supervisor.manager import Supervisor
    from jmi_control.ui.main_window import MainWindow
    sup = Supervisor()
    w = MainWindow(supervisor=sup, poll_ms=200, prompt_project=False)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: bool(w.statuses), timeout=10000)
    assert w.statuses["collector"]["state"] == "disabled"   # offline by default
    assert w.statuses["web"]["state"] == "stopped"
    assert not w.btn_open.isEnabled() and not w.btn_api.isEnabled()
    urls = w.urls()
    assert urls["frontend"].endswith(":8740/") and urls["api_docs"].endswith("/api/v1/docs")
    assert "Django admin" in w.pages["Dashboard"].links.text() and urls["django_admin"].endswith("/admin/")
    for i in range(len(w.pages)):
        w.nav.setCurrentRow(i)
    w._quitting = True
    w.timer.stop()


def test_independent_of_django_project():
    """The Control Board must not import Django or any package of the JMI Django project."""
    import subprocess
    import sys
    code = ("import sys, jmi_control.ui.main_window, jmi_control.supervisor, jmi_control.dbtools, jmi_control.cli; "
            "bad = [m for m in sys.modules if m.split('.')[0] in ('django', 'backend', 'jmi_shared', 'ai_engine', "
            "'data_import', 'scraping', 'database')]; assert not bad, bad; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


def test_dbtools_roundtrip(tmp_path):
    import sqlite3

    from jmi_control import dbtools
    db = tmp_path / "jmi.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE jobs_job (id INTEGER PRIMARY KEY)")
    con.executemany("INSERT INTO jobs_job VALUES (?)", [(1,), (2,)])
    con.commit()
    con.close()
    b = dbtools.backup(db, tmp_path / "b")
    assert dbtools.verify(b)["ok"] and dbtools.read_manifest(b)["counts"]["jobs_job"] == 2
    db.write_bytes(b"")
    dbtools.restore(b, db, tmp_path / "b")
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM jobs_job").fetchone()[0] == 2


def test_contract_matches_project_when_available(tmp_path, monkeypatch):
    """If the Django project is importable (dev checkout), both must agree on the file layout."""
    import importlib.util
    import sys
    proj = os.environ.get("JMI_PROJECT_DIR")
    if not proj or not importlib.util.find_spec:
        pytest.skip("set JMI_PROJECT_DIR to compare with the project's jmi_shared")
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    sys.path.insert(0, proj)
    from jmi_shared.paths import get_paths as project_paths

    from jmi_control.contract import get_paths
    a, b = get_paths(), project_paths()
    assert (a.data, a.config, a.logs, a.run, a.db_file, a.config_file, a.state_file, a.netpolicy_file) == \
           (b.data, b.config, b.logs, b.run, b.db_file, b.config_file, b.state_file, b.netpolicy_file)


def test_unconfigured_project_never_uses_own_python(tmp_path, monkeypatch):
    """Regression: without a configured project the Control Board must refuse to start services
    (it previously fell back to its own interpreter, which has no Django)."""
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    monkeypatch.delenv("JMI_PROJECT_DIR", raising=False)
    from jmi_control.contract import ProjectNotConfigured, is_configured, python_executable
    from jmi_control.supervisor.manager import Supervisor
    assert not is_configured()
    with pytest.raises(ProjectNotConfigured):
        python_executable()
    ok, msg = Supervisor().start("web")
    assert not ok and "not configured" in msg.lower() or "unknown" in msg.lower()


def test_configure_project_from_checkout(tmp_path, monkeypatch):
    proj = os.environ.get("JMI_PROJECT_DIR")
    if not proj:
        pytest.skip("set JMI_PROJECT_DIR to a jobmarketintel checkout with a .venv")
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    from jmi_control.contract import configure_project, is_configured, load_config
    res = configure_project(proj)
    assert is_configured() and load_config()["runtime"]["python"].endswith("python") and "Django" in res["detail"]


@pytest.mark.qt
def test_incomplete_install_warning(qtbot, tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("JMI_HOME", str(tmp_path))
    (tmp_path / "install.json").write_text(json.dumps({"incomplete": True, "installing_version": "1.0.0"}))
    from jmi_control.supervisor.manager import Supervisor
    from jmi_control.ui.main_window import MainWindow
    w = MainWindow(supervisor=Supervisor(), poll_ms=200, prompt_project=False)
    qtbot.addWidget(w)
    w.pages["Dashboard"].update_install_warning()
    assert w.pages["Dashboard"].install_warning.isVisibleTo(w) or "incomplete" in w.pages["Dashboard"].install_warning.text()
    w._quitting = True
    w.timer.stop()
