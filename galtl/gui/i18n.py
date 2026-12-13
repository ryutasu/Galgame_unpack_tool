"""介面語言：繁體中文（原文）或簡體中文（顯示時用 OpenCC 轉換，不維護第二份字串）。

只轉「程式裡寫的介面字串」：從 galtl 原始碼收集所有含中文的字串常數與 f-string 樣板，
顯示時整句比對常數或樣板，只換樣板裡的固定文字；樣板的 {…} 填進來的使用者資料
（原文、譯文、譯者名、路徑、術語）原樣保留。比對不到的字串一律不動。

轉換點：每個元件第一次顯示時（Show 事件）掃一次它的文字，之後透過幾個常用 setter 即時轉。
打包版沒有 .py 原始碼，建置時先執行 python -m galtl.gui.i18n 產生 ui_strings.json。
"""
from __future__ import annotations

import ast
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

HANT, HANS = "zh-Hant", "zh-Hans"
LANGS = {HANT: "繁體中文", HANS: "简体中文"}  # 選單上各用自己的寫法
KEY = "ui_lang"  # QSettings("galtl", "gui")
CATALOG = Path(__file__).with_name("ui_strings.json")
SRC = Path(__file__).resolve().parents[1]  # galtl/
CJK = re.compile(r"[㐀-鿿]")
HOLE = "\x00"  # 樣板裡 {…} 的位置


# ---- 收集介面字串（不需要 Qt） ----

def collect(root: Path = SRC) -> dict:
    """{"literals": [...], "templates": [[固定文字, ...], ...]}；樣板的固定文字之間各有一個 {…}。"""
    literals, templates = set(), set()
    for py in sorted(root.rglob("*.py")):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                parts = [""]
                for v in node.values:
                    if isinstance(v, ast.Constant):
                        parts[-1] += str(v.value)
                    else:
                        parts.append("")
                if len(parts) > 1 and CJK.search("".join(parts)):
                    templates.add(HOLE.join(parts))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and CJK.search(node.value):
                literals.add(node.value)
    return {"literals": sorted(literals), "templates": sorted(templates)}


@lru_cache(maxsize=None)
def catalog() -> dict:
    if CATALOG.exists():
        return json.loads(CATALOG.read_text(encoding="utf-8"))
    return collect()


# ---- 轉換 ----

class Converter:
    def __init__(self, cat: dict, conv):
        self.conv = conv
        self.literals = set(cat["literals"])
        self.templates = []
        for t in cat["templates"]:
            parts = t.split(HOLE)
            rx = re.compile("(.*?)".join(re.escape(p) for p in parts) + r"\Z", re.S)
            self.templates.append((len("".join(parts)), parts, rx))
        self.templates.sort(key=lambda x: -x[0])  # 固定文字多的先比，最具體的樣板勝出
        self.cache: dict[str, str] = {}

    def __call__(self, text):
        if not isinstance(text, str) or not text or not CJK.search(text):
            return text
        if text in self.cache:
            return self.cache[text]
        out = text
        if text in self.literals:
            out = self.conv(text)
        else:
            for _, parts, rx in self.templates:
                if parts[0] and not text.startswith(parts[0]):
                    continue
                m = rx.match(text)
                if m:
                    holes = [h if h not in self.literals else self.conv(h) for h in m.groups()]  # 填進來的介面字串（如狀態名）也轉
                    out = "".join(self.conv(p) + (holes[i] if i < len(holes) else "") for i, p in enumerate(parts))
                    break
        if len(self.cache) < 20000:
            self.cache[text] = out
        return out


# ---- 安裝到 Qt ----

_installed: dict = {}


def tr(text: str) -> str:
    """給不經過元件 setter 的介面字串用（例如清單項目）；沒切簡體時原樣回傳。"""
    return _installed["tr"](text) if _installed else text


def current() -> str:
    from PySide6.QtCore import QSettings
    return QSettings("galtl", "gui").value(KEY, HANT)


def install(app, lang: str | None = None) -> bool:
    """lang（預設讀 QSettings）是簡體時開始轉換；回傳是否有安裝。"""
    if (lang or current()) != HANS or _installed:
        return False
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (
        QAbstractButton, QComboBox, QFileDialog, QGroupBox, QLabel, QLineEdit, QMenu, QMenuBar, QPlainTextEdit,
        QProgressDialog, QStatusBar, QTabWidget, QTableWidget, QToolBar, QWidget,
    )

    from galtl.tools import zhconv
    tr = Converter(catalog(), lambda s: zhconv.convert(s, HANT, HANS))

    def patch(cls, name, idx=0):
        orig = getattr(cls, name)

        def wrapper(self, *args, **kw):
            if len(args) > idx:
                args = (*args[:idx], tr(args[idx]), *args[idx + 1:])
            return orig(self, *args, **kw)
        _installed.setdefault("patches", []).append((cls, name, orig))
        setattr(cls, name, wrapper)
        return orig

    o = {}
    for cls, name in ((QLabel, "setText"), (QAbstractButton, "setText"), (QAction, "setText"),
                      (QAction, "setToolTip"), (QWidget, "setToolTip"), (QWidget, "setWindowTitle"),
                      (QStatusBar, "showMessage"), (QProgressDialog, "setLabelText"),
                      (QLineEdit, "setPlaceholderText"), (QPlainTextEdit, "setPlaceholderText"),
                      (QGroupBox, "setTitle"), (QMenu, "setTitle")):
        o[cls, name] = patch(cls, name)
    for name in ("getExistingDirectory", "getOpenFileName", "getSaveFileName"):  # 系統檔案對話框的標題
        orig = getattr(QFileDialog, name)
        _installed["patches"].append((QFileDialog, name, orig))
        setattr(QFileDialog, name, staticmethod(
            lambda parent=None, caption="", *a, _o=orig, **k: _o(parent, tr(caption), *a, **k)))

    def actions(acts):
        for a in acts:
            o[QAction, "setText"](a, tr(a.text()))
            o[QAction, "setToolTip"](a, tr(a.toolTip()))

    def walk(w):
        """元件建立時用建構子參數給的文字不會經過 setter，第一次顯示時補轉。"""
        o[QWidget, "setToolTip"](w, tr(w.toolTip()))
        if w.isWindow():
            o[QWidget, "setWindowTitle"](w, tr(w.windowTitle()))
        if isinstance(w, QLabel):
            o[QLabel, "setText"](w, tr(w.text()))
        elif isinstance(w, QAbstractButton):
            o[QAbstractButton, "setText"](w, tr(w.text()))
        elif isinstance(w, QLineEdit):
            o[QLineEdit, "setPlaceholderText"](w, tr(w.placeholderText()))
        elif isinstance(w, QPlainTextEdit):
            o[QPlainTextEdit, "setPlaceholderText"](w, tr(w.placeholderText()))
        elif isinstance(w, QGroupBox):
            o[QGroupBox, "setTitle"](w, tr(w.title()))
        elif isinstance(w, QComboBox):
            for i in range(w.count()):
                w.setItemText(i, tr(w.itemText(i)))
        elif isinstance(w, QTabWidget):
            for i in range(w.count()):
                w.setTabText(i, tr(w.tabText(i)))
        elif isinstance(w, QTableWidget):
            for i in range(w.columnCount()):
                item = w.horizontalHeaderItem(i)
                if item:
                    item.setText(tr(item.text()))
        if isinstance(w, (QMenu, QMenuBar, QToolBar)):
            actions(w.actions())
        if isinstance(w, QMenu):
            o[QMenu, "setTitle"](w, tr(w.title()))

    class Filter(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Show and isinstance(obj, QWidget):
                walk(obj)
            return False

    f = Filter(app)
    app.installEventFilter(f)
    _installed.update(filter=f, app=app, tr=tr)
    for w in app.allWidgets():  # 已經顯示的元件
        if w.isVisible():
            walk(w)
    _convert_constants(tr)
    return True


def _convert_constants(tr):
    """表格模型直接回傳的介面文字（狀態名、欄名）不經過元件，換掉模組常數。"""
    from . import app as gui_app
    _installed["constants"] = (dict(gui_app.STATUS_TEXT), list(gui_app.EntryModel.HEADERS))
    for k, v in gui_app.STATUS_TEXT.items():
        gui_app.STATUS_TEXT[k] = tr(v)
    gui_app.EntryModel.HEADERS[:] = [tr(h) for h in gui_app.EntryModel.HEADERS]


def uninstall():
    """測試用：還原 setter 與常數。已轉換過的畫面不會轉回去。"""
    if not _installed:
        return
    for cls, name, orig in reversed(_installed.get("patches", [])):
        setattr(cls, name, orig)
    _installed["app"].removeEventFilter(_installed["filter"])
    from . import app as gui_app
    status, headers = _installed["constants"]
    gui_app.STATUS_TEXT.update(status)
    gui_app.EntryModel.HEADERS[:] = headers
    _installed.clear()


if __name__ == "__main__":  # 建置打包版前執行：python -m galtl.gui.i18n
    CATALOG.write_text(json.dumps(collect(), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(CATALOG, file=sys.stderr)
