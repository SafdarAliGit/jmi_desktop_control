"""JMI Control Board entry point:  python -m jmi_control  (or the jmi-control command)"""
from __future__ import annotations

import argparse
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(description="JMI Control Board")
    ap.add_argument("--start-all", action="store_true", help="start all services on launch")
    ap.add_argument("--headless", choices=["start", "stop", "status", "restart"], help="CLI mode without GUI (for scripts/CI)")
    ap.add_argument("--project", metavar="DIR", help="point this data folder at a Django project source checkout (uses DIR/.venv)")
    ap.add_argument("--python", metavar="EXE", help="with --project: the project's Python interpreter (default DIR/.venv)")
    ap.add_argument("--admin-user", metavar="NAME", help="create/reset an administrator (password: JMI_ADMIN_PASSWORD or prompt)")
    args = ap.parse_args(argv)
    if args.project:
        from .contract import ProjectNotConfigured, configure_project, get_paths
        try:
            res = configure_project(args.project, args.python)
        except ProjectNotConfigured as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Configured {get_paths().config_file}:\n  project: {res['app_dir']}\n  python:  {res['python']}\n  {res['detail']}")
        if res.get("initialized"):
            print(f"  database initialised: {res['initialized']}")
    if args.admin_user:
        import getpass
        import os
        from .contract import create_admin
        pw = os.environ.get("JMI_ADMIN_PASSWORD") or getpass.getpass(f"Password for {args.admin_user}: ")
        ok, msg = create_admin(args.admin_user, pw)
        print(msg)
        if not ok:
            return 2
    if (args.project or args.admin_user) and not args.headless and not args.start_all:
        return 0
    from .logsetup import configure
    configure()
    if args.headless:
        import json
        import time

        from .supervisor import Supervisor
        sup = Supervisor()
        if args.headless == "start":
            print(json.dumps(sup.start_all(), indent=1))
        elif args.headless == "stop":
            print(json.dumps(sup.stop_all(), indent=1))
        elif args.headless == "restart":
            sup.stop_all()
            print(json.dumps(sup.start_all(), indent=1))
        time.sleep(0.5)
        sup.poll(auto_restart=False)
        print(json.dumps({n: sup.status(n) for n in sup.specs}, indent=1, default=str))
        return 0
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow
    app = QApplication(sys.argv)
    app.setApplicationName("JMI Control Board")
    app.setQuitOnLastWindowClosed(False)
    w = MainWindow(start_all=args.start_all)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
