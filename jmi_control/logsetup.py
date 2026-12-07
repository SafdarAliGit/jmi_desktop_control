import json
import logging
import logging.handlers
import time

from .contract import get_paths


class _Json(logging.Formatter):
    def format(self, r):
        return json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(r.created)), "level": r.levelname,
                           "service": "control", "logger": r.name, "msg": r.getMessage()})


def configure():
    p = get_paths().ensure()
    h = logging.handlers.RotatingFileHandler(p.logs / "control.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(_Json())
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
