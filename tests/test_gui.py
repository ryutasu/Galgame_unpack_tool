"""GUI 流程：用 test_engine 的玩具引擎（加一個會給預覽資源的變體），offscreen 跑。
沒裝 PySide6 / pytest-qt 時跳過。"""
import csv
import os
import shutil

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from galtl import engine  # noqa: E402
from galtl.gui.app import COL_TARGET, COL_VOICE, LANG_KEY, MainWindow, OptionsDialog  # noqa: E402
from galtl.gui.preview import NO_END, NO_START, wrap  # noqa: E402
from galtl.project import Project  # noqa: E402
from test_engine import LinesEngine  # noqa: E402  (匯入即註冊 test-lines)


@engine.register
class RichEngine(LinesEngine):
    """同 LinesEngine，另外照 Entry.meta 共用鍵給背景、立繪、對話框、語音。"""
    name = "test-rich"

    @classmethod
    def detect(cls, game_dir):
        return 1.0 if any(game_dir.glob("*.rich")) else 0.0

    def unpack(self, game_dir, work_dir):
        super().unpack(game_dir, work_dir)
        shutil.copytree(game_dir / "res", work_dir / "res")

    def extract(self, work_dir):
        entries = super().extract(work_dir)
        for i, e in enumerate(entries):
            e.meta = {"voice": "v01.wav", "bg": "bg.png" if i == 0 else "bg2.png", "sprites": ["girl.png", "missing.png", {"name": "girl.png", "x": 10, "y": 20}],
                      "textbox": {"rect": [20, 500, 1240, 200]}}
        return entries

    def resource(self, work_dir, name):
        p = work_dir / "res" / name
        return p if p.exists() else None


def make_game(tmp_path, rich=False):
    game = tmp_path / "game"
    game.mkdir()
    (game / "s01.lines").write_text("おはよう\nさようなら\n", encoding="utf-8")
    (game / "s02.lines").write_text("いただきます\n", encoding="utf-8")
    if rich:
        (game / "x.rich").touch()
        (game / "res").mkdir()
        for name, size in (("bg.png", (800, 600)), ("bg2.png", (800, 600)), ("girl.png", (400, 700))):
            img = QImage(*size, QImage.Format_RGB32)
            img.fill(QColor("#556"))
            img.save(str(game / "res" / name))
        (game / "res" / "v01.wav").write_bytes(b"RIFF")
    return game


def open_win(qtbot, tmp_path, cls=LinesEngine):
    w = MainWindow()
    qtbot.addWidget(w)
    w.save_timer.setInterval(50)
    w.new_project(make_game(tmp_path, cls is RichEngine), tmp_path / "proj", cls)  # 背景執行
    qtbot.waitUntil(lambda: w.project is not None, timeout=5000)
    return w


@pytest.fixture
def win(qtbot, tmp_path):
    return open_win(qtbot, tmp_path)


def test_empty_state(qtbot):
    from galtl.gui import theme
    assert not theme.icon("pack").isNull()
    w = MainWindow()
    qtbot.addWidget(w)
    assert w.stack.currentIndex() == 0
    assert not w.pack_act.isEnabled() and not w.save_act.isEnabled()


def test_create_and_filter(win):
    assert win.stack.currentIndex() == 1 and win.pack_act.isEnabled()
    assert win.scenes.count() == 3 and win.scenes.item(0).data(Qt.UserRole + 1) == (0, 3)
    assert win.model.rowCount() == 3
    win.scenes.setCurrentRow(2)
    assert [e.source for e in win.model.rows] == ["いただきます"]
    win.scenes.setCurrentRow(0)
    win.search.setText("さよう")
    assert [e.id for e in win.model.rows] == ["s01#1"]


def test_edit_autosave_and_pack(win, qtbot, monkeypatch):
    root = win.project.root
    assert win.model.setData(win.model.index(0, COL_TARGET), "早安↵第二行")
    assert win.project.entries[0].status == "translated" and win.isWindowModified()
    assert win.scenes.item(0).data(Qt.UserRole + 1) == (1, 3)
    qtbot.waitUntil(lambda: Project.load(root).entries[0].target == "早安\n第二行", timeout=3000)
    assert not win.isWindowModified()

    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: shown.append(a[2]))
    win.pack_act.trigger()
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert "校驗通過" in shown[0]
    assert (root / "out" / "s01.lines").read_text(encoding="utf-8") == "早安\n第二行\nさようなら\n"

    w2 = MainWindow()
    qtbot.addWidget(w2)
    w2.open_project(root)
    assert w2.model.rows[0].target == "早安\n第二行"


def test_reextract_keeps_translation_and_reports_failure(win, qtbot, monkeypatch):
    win.model.setData(win.model.index(0, COL_TARGET), "早安")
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


def test_unsaved_close_asks(win, monkeypatch):
    win.autosave_act.setChecked(False)
    win.model.setData(win.model.index(0, COL_TARGET), "早安")
    assert win.isWindowModified()
    answers = iter([QMessageBox.Cancel, QMessageBox.Save])
    monkeypatch.setattr(QMessageBox, "question", lambda *a: next(answers))
    win.show()
    assert not win.close() and win.isVisible()     # 取消 → 不關
    assert win.close()                               # 儲存 → 存完才關
    assert Project.load(win.project.root).entries[0].target == "早安"


def test_backup_and_csv(win, tmp_path, monkeypatch):
    win.model.setData(win.model.index(0, COL_TARGET), "早安")
    bak = win.save_backup(tmp_path / "bk")
    assert (bak / "project.json").exists() and (bak / "text" / "s01.jsonl").exists()

    path = tmp_path / "t.csv"
    win.export_csv(path)
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    rows[1].update(target="再見", status="")  # status 留空 → 依譯文推定
    rows.append({**rows[0], "id": "nope#0"})
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    win.import_csv(path)
    assert "nope#0" in warned[0]
    assert Project.load(win.project.root).entries[1].target == "再見"
    assert win.scenes.item(0).data(Qt.UserRole + 1) == (2, 3)


def test_preview_with_engine_resources_and_voice(qtbot, tmp_path, monkeypatch):
    w = open_win(qtbot, tmp_path, RichEngine)
    c = w.preview.canvas
    # 圖在背景載入；futures 完成到訊號送達之間有空檔，所以等結果真的進快取
    qtbot.waitUntil(lambda: not c.loading and "bg2.png" in w.pixmaps, timeout=5000)
    assert [pos for _, pos in c.sprites] == [None, QPoint(10, 20)] and not c.loading  # 找不到的立繪略過
    assert w.pixmaps.get("bg2.png") is not None  # 下一句的背景已預載
    assert c.res == (800, 600) and w.preview.tw.value() < 1060  # 沒設過解析度：照背景尺寸換算版面
    assert c.box_rect.width() == 1240 and w.preview.play_btn.isEnabled()
    assert w.model.data(w.model.index(0, COL_VOICE), Qt.DecorationRole) is not None

    played = []
    monkeypatch.setattr(MainWindow, "play_file", lambda self, p: played.append(p.name))
    w.play_voice(0)
    w.preview.play_btn.click()
    assert played == ["v01.wav", "v01.wav"]

    w.model.setData(w.model.index(0, COL_TARGET), "早安")
    assert c.text == "早安"
    w.preview.show_source.setChecked(True)
    assert c.text == "おはよう"
    w.grab()  # 實際跑一次 paintEvent
    w.project.entries[0].meta["screen"] = [640, 480]  # 引擎給的解析度優先
    w.update_preview()
    assert c.screen == (640, 480) and not w.preview.res_w.isEnabled()
    w.grab()
    w.save()  # 不留未儲存狀態，免得關窗時跳詢問框


def test_preview_overflow_and_manual_box(win, tmp_path):
    p = win.preview
    p.lines_box.setValue(1)
    p.tw.setValue(100)
    p.set_scene(target="短")
    assert not p.canvas.overflow()
    p.set_scene(target="這是一句很長很長很長很長很長很長的譯文")
    assert p.canvas.overflow() and "超出" in p.status.text()
    img = tmp_path / "box.png"
    QImage(64, 16, QImage.Format_RGB32).save(str(img))
    p.set_box_image(str(img))
    p.set_scene(target="短")
    assert p.canvas.box_image is not None and p.canvas.box_rect is None
    assert '"box_image"' in (win.project.root / "preview.json").read_text(encoding="utf-8")
    win.grab()


def test_wrap_kinsoku(qapp):
    fm = QFontMetrics(QFont("monospace", 12))
    for text in ("「あいうえお。」かきく、「けこ」さしすせそ！？たちつてと……なにぬねの」",
                 "「你好，这是简体中文。」他说：“我们走吧！”然后……就离开了。",
                 "「你好，這是繁體中文。」他說：「我們走吧！」然後……就離開了。"):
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
    assert d.options() == {LANG_KEY: "zh-Hant", "encoding": "cp932", "charmap": {"简": "簡"}, "n": 3,
                           "repack": "arc"}
    d.lang.setCurrentIndex(d.lang.findData("zh-Hans"))
    assert d.options()[LANG_KEY] == "zh-Hans"


def test_presets_passed_to_new_project(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(LinesEngine, "presets", classmethod(lambda cls: {"demo": {"k": 1}}))
    w = MainWindow()
    qtbot.addWidget(w)
    game = make_game(tmp_path)
    monkeypatch.setattr("galtl.gui.app.QFileDialog.getExistingDirectory",
                        lambda *a: str(game) if "遊戲" in a[1] else str(tmp_path / "proj"))
    monkeypatch.setattr("galtl.gui.app.engine.detect", lambda d: [(1.0, LinesEngine)])
    picks = iter([0, 1])  # 第一個引擎、第一個設定檔
    monkeypatch.setattr("galtl.gui.app.QInputDialog.getItem", lambda *a: (a[3][next(picks)], True))
    w.ask_game()
    qtbot.waitUntil(lambda: w.project is not None, timeout=5000)
    assert w.project.options == {"k": 1}
