"""GUI 基本流程：用 test_engine 的玩具引擎，offscreen 跑。沒裝 PySide6 / pytest-qt 時跳過。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from galtl.gui.app import NO_END, NO_START, MainWindow, OptionsDialog, wrap  # noqa: E402
from galtl.project import Project  # noqa: E402
from test_engine import LinesEngine  # noqa: E402  (匯入即註冊 test-lines)


@pytest.fixture
def win(qtbot, tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "s01.lines").write_text("おはよう\nさようなら\n", encoding="utf-8")
    (game / "s02.lines").write_text("いただきます\n", encoding="utf-8")
    w = MainWindow()
    qtbot.addWidget(w)
    w.new_project(game, tmp_path / "proj", LinesEngine)  # 背景執行
    qtbot.waitUntil(lambda: w.project is not None, timeout=5000)
    return w


def test_create_and_filter(win):
    assert win.scenes.count() == 3 and win.scenes.item(0).text() == "全部（0/3）"
    assert win.model.rowCount() == 3
    win.scenes.setCurrentRow(2)
    assert [e.source for e in win.model.rows] == ["いただきます"]
    win.scenes.setCurrentRow(0)
    win.search.setText("さよう")
    assert [e.id for e in win.model.rows] == ["s01#1"]


def test_edit_autosave_and_pack(win, qtbot, monkeypatch):
    root = win.project.root
    assert win.model.setData(win.model.index(0, 2), "早安↵第二行")
    assert win.project.entries[0].status == "translated"
    assert win.scenes.item(0).text() == "全部（1/3）"
    qtbot.waitUntil(lambda: Project.load(root).entries[0].target == "早安\n第二行", timeout=3000)

    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: shown.append(a[2]))
    qtbot.mouseClick(win.pack_btn, Qt.LeftButton)
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert "校驗通過" in shown[0]
    assert (root / "out" / "s01.lines").read_text(encoding="utf-8") == "早安\n第二行\nさようなら\n"

    # 重開專案資料夾：譯文仍在
    w2 = MainWindow()
    qtbot.addWidget(w2)
    w2.open_project(root)
    assert w2.model.rows[0].target == "早安\n第二行"


def test_reextract_keeps_translation_and_reports_failure(win, qtbot, monkeypatch):
    win.model.setData(win.model.index(0, 2), "早安")
    old = win.project
    win.reextract()
    qtbot.waitUntil(lambda: win.project is not old, timeout=5000)
    assert win.project.entries[0].target == "早安"

    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[2]))
    monkeypatch.setattr(LinesEngine, "repack", lambda *a: 1 / 0)
    win.pack()
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert "ZeroDivisionError" in errors[0]


def test_preview_overflow(win):
    win.preview.lines_box.setValue(1)
    win.preview.width_box.setValue(100)
    win.preview.set_text("短")
    assert not win.preview.canvas.overflow()
    win.preview.set_text("這是一句很長很長很長很長很長很長的譯文")
    assert win.preview.canvas.overflow() and "超框" in win.preview.status.text()
    assert (win.project.root / "preview.json").exists()


def test_wrap_kinsoku(qapp):
    fm = QFontMetrics(QFont("monospace", 12))
    text = "「あいうえお。」かきく、「けこ」さしすせそ！？たちつてと……なにぬねの」"
    for width in range(fm.horizontalAdvance("あ") * 3, fm.horizontalAdvance(text), 7):
        lines = wrap(text, fm, width)
        assert "".join(lines) == text
        assert not any(line[0] in NO_START for line in lines[1:]), (width, lines)
        assert not any(line[-1] in NO_END for line in lines), (width, lines)


def test_options_dialog(qtbot):
    d = OptionsDialog({"encoding": "cp932", "charmap": {"简": "簡"}, "n": 3})
    qtbot.addWidget(d)
    d.add_row("repack", "arc")   # 非 JSON → 字串
    d.add_row("", "ignored")     # 空鍵略過
    assert d.options() == {"encoding": "cp932", "charmap": {"简": "簡"}, "n": 3, "repack": "arc"}
