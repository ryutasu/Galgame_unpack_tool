"""「夜櫻」深色主題：配色、QSS、線條圖示。

長時間對著台詞工作，底色用帶藍的墨色而非純黑；唯一強調色是櫻粉，只用在選取、主要按鈕、進度。
狀態色彼此在色相上分開（灰／薄荷／藍／珊瑚），色弱使用者仍可靠狀態文字辨認。
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

INK = "#1a1b2e"       # 視窗底色
PANEL = "#222439"     # 面板
RAISED = "#2d3050"    # 輸入框、表頭、懸停
LINE = "#3a3d5c"      # 分隔線
TEXT = "#e8e6f2"
MUTED = "#9c9dba"
SAKURA = "#f4a6c0"    # 強調色
SAKURA_DEEP = "#b8577a"
DANGER = "#ff7b72"

STATUS_COLOR = {"untranslated": "#7a7c9c", "translated": "#8fd8b5", "reviewed": "#9db8ff", "stale": "#ff9c8a", "machine": "#e8c37a"}

FONT_FAMILIES = ["Noto Sans TC", "Noto Sans CJK TC", "Microsoft JhengHei UI", "Microsoft JhengHei",
                 "PingFang TC", "Noto Sans CJK JP", "sans-serif"]
if sys.platform == "win32":
    # Noto CJK 沒有 hinting，Windows 小字會糊；正黑體 UI 有完整 hinting 和真的粗體字面，小字清楚
    FONT_FAMILIES = ["Microsoft JhengHei UI", "Microsoft JhengHei", *FONT_FAMILIES]

QSS = f"""
* {{ color: {TEXT}; }}
QMainWindow, QDialog, QWidget#page {{ background: {INK}; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {LINE}; padding: 6px 10px; spacing: 4px; }}
QToolBar::separator {{ background: {LINE}; width: 1px; margin: 6px 8px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px 8px; }}
QToolButton:hover {{ background: {RAISED}; }}
QToolButton:pressed, QToolButton:checked {{ background: {LINE}; }}
QToolButton:disabled {{ color: {MUTED}; }}
QToolButton#primary {{ background: {SAKURA}; color: {INK}; padding: 5px 16px; }}
QToolButton#primary:hover {{ background: #f8bdd1; }}
QToolButton#primary:disabled {{ background: {RAISED}; color: {MUTED}; }}
QMenuBar {{ background: {PANEL}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {RAISED}; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; border-top: 1px solid {LINE}; }}
QSplitter::handle {{ background: {LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QListWidget, QTableView, QTableWidget {{ background: {PANEL}; border: none; outline: none; }}
QListWidget {{ padding: 6px; }}
QListWidget::item {{ padding: 4px; border-radius: 4px; }}
QListWidget::item:selected {{ background: {RAISED}; color: {TEXT}; }}
QTabWidget::pane {{ border: 1px solid {LINE}; border-radius: 8px; background: {INK}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 7px 16px; border: none;
                border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {SAKURA}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QRadioButton {{ spacing: 8px; padding: 6px 0 2px 0; color: {MUTED}; }}
QRadioButton:checked {{ color: {SAKURA}; }}
QLabel#candidate {{ background: {RAISED}; border-radius: 6px; padding: 8px 10px; margin-left: 24px; font-size: 15px; }}
QTableView {{ gridline-color: {LINE}; selection-background-color: {RAISED}; selection-color: {TEXT};
              alternate-background-color: #25273e; }}
QTableView::item {{ padding: 4px 8px; }}
QTableView::item:selected {{ background: {RAISED}; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {LINE};
                        padding: 6px 8px; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}
QLineEdit, QSpinBox, QComboBox, QFontComboBox, QPlainTextEdit, QTextBrowser {{
    background: {RAISED}; border: 1px solid {LINE}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {SAKURA_DEEP}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QFontComboBox:focus, QPlainTextEdit:focus {{ border-color: {SAKURA}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE}; selection-background-color: {RAISED}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QPushButton {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 6px; padding: 7px 16px; }}
QPushButton:hover {{ border-color: {SAKURA}; }}
QPushButton:focus {{ border-color: {SAKURA}; }}
QPushButton#primary {{ background: {SAKURA}; color: {INK}; border: none; }}
QPushButton#primary:hover {{ background: #f8bdd1; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; border: none; width: 10px; height: 10px; }}
QScrollBar::handle {{ background: {LINE}; border-radius: 5px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; }}
QLabel#h1 {{ font-size: 26px; font-weight: 700; }}
QLabel#h2 {{ font-size: 16px; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#context {{ color: {MUTED}; padding: 2px 4px; }}
QLabel#danger {{ color: {DANGER}; }}
QGroupBox {{ border: 1px solid {LINE}; border-radius: 8px; margin-top: 14px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; color: {MUTED}; }}
QProgressDialog QLabel {{ min-width: 280px; }}
QProgressBar {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {SAKURA_DEEP}; border-radius: 3px; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}
"""

# 24×24 線條圖示（stroke 版面），{c} 會換成顏色
_PATHS = {
    "game": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M12 10v6 M9 13h6",
    "project": "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18",
    "save": "M5 3h11l3 3v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z M8 3v5h7V3 M7 21v-7h10v7",
    "backup": "M9 9h11v11H9z M5 15H4V4h11v1",
    "export": "M12 3v12 M7 10l5 5 5-5 M4 20h16",
    "import": "M12 16V4 M7 9l5-5 5 5 M4 20h16",
    "options": "M4 6h9 M17 6h3 M4 12h3 M11 12h9 M4 18h11 M19 18h1 M15 4v4 M9 10v4 M17 16v4",
    "refresh": "M20 12a8 8 0 1 1-2.4-5.7 M20 4v5h-5",
    "pack": "M3 7l9-4 9 4v10l-9 4-9-4z M3 7l9 4 9-4 M12 11v10",
    "review": "M5 12l5 5 9-10",
    "play": "M8 5v14l11-7z",
    "copy": "M9 9h11v11H9z M5 15H4V4h11v1",
    "apply": "M12 3v10 M8 9l4 4 4-4 M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5",
    "merge": "M6 3v4a5 5 0 0 0 5 5h2a5 5 0 0 1 5 5v4 M18 3v4a5 5 0 0 1-5 5 M3 18l3 3 3-3",
    "search": "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z M20 20l-4-4",
    "translate": "M4 5h8 M8 3v2 M5 9c2 3 4 4 7 5 M11 5c-1 4-3 7-7 9 M13 21l4-10 4 10 M14.5 17h5",
}


def icon(name: str, color: str = TEXT) -> QIcon:
    fill = color if name == "play" else "none"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{fill}" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="{_PATHS[name]}"/></svg>')
    pm = QPixmap(48, 48)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p)
    p.end()
    return QIcon(pm)


def ui_font(size: int = 10) -> QFont:
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSize(size)
    return f


def apply(app) -> None:
    app.setStyle("Fusion")  # Fusion 完整吃 QSS，各平台外觀一致
    app.setFont(ui_font())
    pal = app.palette()
    pal.setColor(QPalette.PlaceholderText, QColor(MUTED))  # 譯文框的半透明提示字
    app.setPalette(pal)
    app.setStyleSheet(QSS)
