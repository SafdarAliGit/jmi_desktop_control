QSS = """
QWidget { font-size: 13px; }
QMainWindow, QWidget#root { background: #f6f6f4; }
QListWidget#nav { background: #fcfcfb; border: none; border-right: 1px solid #e2e1dc; padding: 8px; }
QListWidget#nav::item { padding: 8px 10px; border-radius: 6px; color: #52514e; }
QListWidget#nav::item:selected { background: #e3edf9; color: #2a78d6; }
QFrame[class="card"] { background: #fcfcfb; border: 1px solid #e2e1dc; border-radius: 8px; }
QLabel[class="h1"] { font-size: 18px; font-weight: 600; }
QLabel[class="muted"] { color: #75746f; }
QLabel[class="big"] { font-size: 20px; font-weight: 600; }
QPushButton { padding: 6px 12px; border-radius: 6px; border: 1px solid #d6d5cf; background: #fcfcfb; }
QPushButton:hover { background: #f0efec; }
QPushButton:disabled { color: #a3a29c; }
QPushButton[class="primary"] { background: #2a78d6; color: white; border: none; }
QPushButton[class="primary"]:hover { background: #256abf; }
QPushButton[class="primary"]:disabled { background: #9ec5f4; color: white; }
QPushButton[class="danger"] { background: #d03b3b; color: white; border: none; }
QTableWidget { background: #fcfcfb; border: 1px solid #e2e1dc; border-radius: 8px; gridline-color: #eeede8; }
QHeaderView::section { background: #f0efec; border: none; padding: 6px; color: #52514e; }
QPlainTextEdit { background: #111; color: #ddd; font-family: Consolas, "DejaVu Sans Mono", monospace; font-size: 12px; border-radius: 6px; }
QLineEdit, QSpinBox, QComboBox { padding: 4px 6px; border: 1px solid #d6d5cf; border-radius: 6px; background: white; }
"""

STATE_COLORS = {"running": "#0ca30c", "ok": "#0ca30c", "starting": "#fab219", "unhealthy": "#ec835a", "crashed": "#ec835a",
                "failed": "#d03b3b", "problem": "#d03b3b", "stopped": "#75746f", "disabled": "#a3a29c"}
