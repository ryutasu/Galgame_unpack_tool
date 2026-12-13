"""GUI 流程：用 test_engine 的玩具引擎（加一個會給預覽資源的變體），offscreen 跑。
沒裝 PySide6 / pytest-qt 時跳過。"""
import csv
import os
import shutil
from pathlib import Path
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()  # QSettings（字級、介面縮放）不寫到真的使用者設定
os.environ["GALTL_CONFIG_DIR"] = tempfile.mkdtemp()  # 譯者名稱也一樣
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLabel, QMessageBox, QPushButton, QToolBar  # noqa: E402

from galtl import collab, engine, settings  # noqa: E402
from galtl.gui.app import (  # noqa: E402
    COL_TARGET, COL_VOICE, LANG_KEY, Cancelled, MainWindow, OptionsDialog, export_game,
)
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


@pytest.fixture(autouse=True)
def no_modal(monkeypatch):
    """測試失敗時收尾關窗會問「要先儲存嗎」，offscreen 沒人按就卡死；預設回答不存。"""
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Discard)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(f"錯誤對話框：{a[2]}"))
    QSettings("galtl", "gui").clear()  # 版面、字級不跨測試殘留


@pytest.fixture
def win(qtbot, tmp_path):
    return open_win(qtbot, tmp_path)


def plan(dest, mode="normal", src="zh-Hant", langs=None, idiom=True, **kw):
    """輸出精靈的結果（ExportWizard.plan 的格式），測試直接給，不走精靈畫面。"""
    return {"mode": mode, "src": src, "langs": langs or [src], "idiom": idiom, "fonts": {}, "font_files": {},
            "base": None, "dest": dest, **kw}


def run_export(win, qtbot, monkeypatch, p):
    """背景輸出並等到「完成」畫面；回傳 ExportDone（含 how、notes）。"""
    from galtl.gui import export as ex
    done = []
    monkeypatch.setattr(ex.ExportDone, "exec", lambda self: done.append(self) or 0)
    qtbot.waitUntil(win.export_act.isEnabled, timeout=5000)  # 建專案的工作結束後按鈕才重新啟用（排隊的訊號）
    task = win.export_game(plan=p)
    qtbot.waitUntil(lambda: bool(done), timeout=10000)
    task.wait()
    return done[0]


def test_empty_state(qtbot):
    from galtl.gui import theme
    assert not theme.icon("pack").isNull()
    w = MainWindow()
    qtbot.addWidget(w)
    assert w.stack.currentIndex() == 0
    assert not w.export_act.isEnabled() and not w.save_act.isEnabled()


def test_create_and_filter(win):
    assert win.stack.currentIndex() == 1 and win.export_act.isEnabled()
    assert win.scenes.count() == 3 and win.scenes.item(0).data(Qt.UserRole + 1) == (0, 3)
    assert win.model.rowCount() == 3
    win.scenes.setCurrentRow(2)
    assert [e.source for e in win.model.rows] == ["いただきます"]
    win.scenes.setCurrentRow(0)
    win.search.setText("さよう")
    assert [e.id for e in win.model.rows] == ["s01#1"]


def test_edit_autosave_and_pack(win, qtbot, monkeypatch, tmp_path):
    root = win.project.root
    assert win.model.setData(win.model.index(0, COL_TARGET), "早安\n第二行")
    assert win.project.entries[0].status == "translated" and win.isWindowModified()
    assert win.scenes.item(0).data(Qt.UserRole + 1) == (1, 3)
    qtbot.waitUntil(lambda: Project.load(root).entries[0].target == "早安\n第二行", timeout=3000)
    assert not win.isWindowModified()

    done = run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel"))
    assert not done.notes and "Locale Emulator" in done.how  # 校驗通過、沒有注意事項
    assert (tmp_path / "rel" / "s01.lines").read_text(encoding="utf-8") == "早安\n第二行\nさようなら\n"

    w2 = MainWindow()
    qtbot.addWidget(w2)
    w2.open_project(root)
    assert w2.model.rows[0].target == "早安\n第二行"


def test_reextract_keeps_translation_and_reports_failure(win, qtbot, monkeypatch, tmp_path):
    win.model.setData(win.model.index(0, COL_TARGET), "早安")
    old = win.project
    win.reextract()
    qtbot.waitUntil(lambda: win.project is not old, timeout=5000)
    assert win.project.entries[0].target == "早安"

    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[2]))
    monkeypatch.setattr(LinesEngine, "repack", lambda *a: 1 / 0)
    qtbot.waitUntil(win.export_act.isEnabled, timeout=5000)
    win.export_game(plan=plan(tmp_path / "rel"))
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert "ZeroDivisionError" in errors[0] and "原因" in errors[0] and "下一步" in errors[0]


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
    picks = iter([1])  # 只有一個引擎不必問；資料夾名對不上設定檔才問，選第一個設定檔
    monkeypatch.setattr("galtl.gui.app.QInputDialog.getItem", lambda *a: (a[3][next(picks)], True))
    w.ask_game()
    qtbot.waitUntil(lambda: w.project is not None, timeout=5000)
    assert w.project.options == {"k": 1}


def test_editor_enter_commits_and_moves_next(win, qtbot):
    win.table.selectRow(0)
    ed = win.editor.target
    assert ed.placeholderText() and win.editor.source.isReadOnly()
    assert win.editor.source.toPlainText() == win.model.rows[0].source
    ed.setFocus()
    ed.insertPlainText("早安")  # QTest 打不了非 ASCII 字
    qtbot.keyClick(ed, Qt.Key_Return, Qt.ShiftModifier)  # Shift+Enter 換行
    ed.insertPlainText("第二行")
    qtbot.keyClick(ed, Qt.Key_Return)                     # Enter 存入並跳下一句
    assert win.model.rows[0].target == "早安\n第二行"
    assert win.table.currentIndex().row() == 1 and ed.toPlainText() == ""
    ed.insertPlainText("再見")
    win.table.selectRow(0)                                # 沒按 Enter 直接換句也不會丟字
    assert win.model.rows[1].target == "再見"
    assert not win.model.flags(win.model.index(0, COL_TARGET)) & Qt.ItemIsEditable


def test_copy_source_and_zoom(win):
    win.table.selectRow(1)
    win.copy_source()
    assert QApplication.clipboard().text() == win.model.rows[1].source
    pt = win.text_pt
    win.zoom_text(2)
    assert win.text_pt == pt + 2 and "pt" in win.table.styleSheet()
    assert MainWindow().text_pt == pt + 2  # 重開還記得
    win.zoom_text(0)
    assert win.text_pt == pt


def test_preview_fit_and_popout(win, qtbot):
    pv = win.preview
    pv.fit_act.setChecked(False)
    assert pv.canvas.size().toTuple() == tuple(pv.canvas.res)
    pv.fit_act.setChecked(True)
    pv.pop_act.setChecked(True)
    assert pv.pop_win is not None and pv.scroll.window() is pv.pop_win
    pv.pop_win.close()  # 關視窗就搬回主畫面
    assert not pv.pop_act.isChecked() and pv.scroll.window() is win


def test_export_full_game(tmp_path):
    game, out, dest = tmp_path / "game", tmp_path / "proj" / "out", tmp_path / "dest"
    for d in (game / "save", out, dest):
        d.mkdir(parents=True)
    (game / "data.arc").write_bytes(b"original")
    (game / "game.exe").write_bytes(b"exe")
    (game / "save" / "s1.sav").write_bytes(b"save")
    (out / "data.arc").write_bytes(b"patched")
    (dest / "mine.txt").write_bytes(b"keep me")
    (out / "charmap.tsv").write_bytes(b"not a game file")
    steps = []
    n = export_game(game, out, dest, ["save"], lambda *a: steps.append(a), extras=["*.tsv"])
    assert not (dest / "charmap.tsv").exists()
    assert (dest / "data.arc").read_bytes() == b"patched" and (dest / "game.exe").read_bytes() == b"exe"
    assert not (dest / "save").exists() and (dest / "mine.txt").read_bytes() == b"keep me"
    assert (game / "data.arc").read_bytes() == b"original"  # 原遊戲不動
    assert n == len(b"patched") + len(b"exe") and steps[-1][1] == 1.0
    with pytest.raises(ValueError):
        export_game(game, out, game / "sub", [])
    with pytest.raises(ValueError):  # 輸出到專案資料夾裡，下次打包清 out/ 時會被波及
        export_game(game, out, tmp_path / "proj" / "release", [])

    def cancel(*_):
        raise Cancelled
    with pytest.raises(Cancelled):
        export_game(game, out, tmp_path / "dest2", [], cancel)
    assert not list((tmp_path / "dest2").rglob("*.part"))  # 取消時不留下寫一半的檔
    assert not [f for f in (tmp_path / "dest2").rglob("*") if f.is_file()]


def test_export_copies_font_folder(tmp_path):
    game, out = tmp_path / "game", tmp_path / "proj" / "out"
    for d in (game, out, tmp_path / "proj" / "font" / "sub"):
        d.mkdir(parents=True)
    (game / "game.exe").write_bytes(b"exe")
    export_game(game, out, tmp_path / "plain")
    assert not (tmp_path / "plain" / "漢化字型").exists()  # font/ 沒檔案就不建
    (tmp_path / "proj" / "font" / "借字.ttf").write_bytes(b"ttf")
    (tmp_path / "proj" / "font" / "sub" / "OFL.txt").write_bytes(b"ofl")
    export_game(game, out, tmp_path / "rel")
    assert (tmp_path / "rel" / "漢化字型" / "借字.ttf").read_bytes() == b"ttf"
    assert (tmp_path / "rel" / "漢化字型" / "sub" / "OFL.txt").read_bytes() == b"ofl"


def test_translator_name_context_comments_and_filter(win, qtbot, monkeypatch):
    settings.set_user_name("")
    assert QSettings("galtl", "gui").value("name_asked", False, bool)  # 開 win 時問過一次（按了取消）
    w3 = MainWindow()
    qtbot.addWidget(w3)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: pytest.fail("按過取消就不再每次問"))
    w3.open_project(win.project.root)
    qtbot.wait(10)
    QSettings("galtl", "gui").remove("name_asked")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("小明", True))
    w2 = MainWindow()
    qtbot.addWidget(w2)
    w2.open_project(win.project.root)
    qtbot.waitUntil(lambda: settings.user_name() == "小明", timeout=2000)  # 第一次開專案就問名字

    w2.table.selectRow(1)
    ed = w2.editor
    assert "おはよう" in ed.prev_ctx.text() and "下一句：（無）" == ed.next_ctx.text()  # 同場景前後文
    ed.target.setFocus()
    ed.target.insertPlainText("再見")
    qtbot.keyClick(ed.target, Qt.Key_Return)
    e = w2.project.entries[1]
    assert e.translator == "小明" and e.updated
    assert "小明" in w2.model.data(w2.model.index(1, 4))
    w2.table.selectRow(1)
    ed.comment_edit.setText("這句語氣再柔一點")
    ed.comment_edit.returnPressed.emit()
    assert e.comments[0]["author"] == "小明" and "留言 1" in w2.model.data(w2.model.index(1, 4))
    assert not ed.comments.isHidden()

    f = w2.translator_filter
    w2.refresh_translators()
    f.setCurrentIndex(f.findData("=小明"))
    assert [x.id for x in w2.model.rows] == [e.id]


def test_export_pack_and_merge_dialog(win, qtbot, tmp_path, monkeypatch):
    from galtl.gui.merge import MergeDialog
    settings.set_user_name("統整")
    main = win.project
    # 兩位組員：A 翻第 1、2 句，B 翻第 1 句（和 A 不同）、第 3 句
    others = []
    for name, texts in (("A", {0: "早安", 1: "再見"}), ("B", {0: "早上好", 2: "我開動了"})):
        p = Project.load(main.root)
        for i, t in texts.items():
            p.entries[i].set_target(t, name)
        p.entries[1].status = "reviewed" if name == "A" else p.entries[1].status
        pack = tmp_path / f"{name}.galtr"
        p.export_translations(pack, name)
        others.append(pack)
    assert win.export_translations(tmp_path / "me.galtr") == 0  # 主專案還沒譯文

    dlg = MergeDialog(main, win)
    qtbot.addWidget(dlg)
    for pack in others:
        dlg.add_pack(str(pack))
    assert dlg.source_list.count() == 2
    s = dlg.run_merge()
    assert s.adopted == 2 and len(s.conflicts) == 1
    assert Project.load(main.root).entries[2].target == "我開動了"  # 直接採用的已存檔
    assert collab.session_path(main).exists()

    dlg.conflict_list.setCurrentRow(0)
    assert len(dlg.cand_group.buttons()) == 2
    dlg.cand_group.button(1).click()
    assert s.conflicts[0].choice == 1 and dlg.conflict_label(s.conflicts[0]).startswith("✓")
    dlg.custom.setPlainText("早安呀")
    assert s.conflicts[0].custom == "早安呀"
    dlg.reject()  # 關掉：決議進度保留
    dlg2 = MergeDialog(main, win)
    qtbot.addWidget(dlg2)
    assert dlg2.session.conflicts[0].custom == "早安呀"
    dlg2.apply()
    assert main.entries[0].target == "早安呀" and main.entries[0].translator == "統整"
    dlg2.reject()
    assert not collab.session_path(main).exists()  # 全部處理完就不再接續


def test_merge_from_packed_game_in_background(win, qtbot, tmp_path):
    from galtl.gui.app import build
    from galtl.gui.merge import MergeDialog
    other = Project.load(win.project.root)
    other.entries[0].set_target("早安", "C")
    out, _ = build(other)
    shutil.copytree(out, tmp_path / "c_game")
    dlg = MergeDialog(win.project, win)
    qtbot.addWidget(dlg)
    task = dlg.add_game(str(tmp_path / "c_game"), "C")
    qtbot.waitUntil(lambda: dlg.source_list.count() == 1, timeout=5000)
    task.wait()
    assert dlg.run_merge().adopted == 1 and win.project.entries[0].target == "早安"
    dlg.reject()


def _charmap_repack(monkeypatch, cmap):
    """讓玩具引擎打包時像 BGI/QLIE 一樣輸出借字表。"""
    import json as _json
    orig = LinesEngine.repack

    def repack(self, work, out):
        orig(self, work, out)
        (Path(out) / "galtl_charmap.json").write_text(_json.dumps(cmap, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(LinesEngine, "repack", repack)


def test_export_makes_borrow_font_automatically(win, qtbot, tmp_path, monkeypatch):
    """一般版：打包用了借字表就自動用內建底字型產生借字字型，放進成品的「漢化字型」，譯者不必按任何按鈕。"""
    pytest.importorskip("fontTools")
    from fontTools.ttLib import TTFont

    from galtl.tools import fontgen
    base = tmp_path / "fonts"
    base.mkdir()
    fontgen.tiny_font({"這": 500, "A": 300}, base / fontgen.BASE_FONT)  # 假的內建字型（不放真實字型檔）
    (base / fontgen.BASE_LICENSE).write_text("SIL Open Font License", encoding="utf-8")
    monkeypatch.setattr(fontgen, "BASE_DIR", base)
    _charmap_repack(monkeypatch, {"這": "A", "們": "B"})
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: pytest.fail("不該要使用者找字型檔"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: pytest.fail("不該要使用者取字型名"))
    done = run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel"))
    folder = tmp_path / "rel" / "漢化字型"
    cmap = TTFont(str(folder / "GalTL Gothic.ttf")).getBestCmap()
    assert cmap[ord("A")] == cmap[ord("這")]
    assert (folder / "OFL.txt").exists() and "GalTL Gothic" in (folder / "安裝說明.txt").read_text(encoding="utf-8-sig")
    assert Project.load(win.project.root).options["font_name"] == "GalTL Gothic"  # 記進專案，引擎打包時換遊戲字型
    assert "安裝「漢化字型」" in done.how and any("缺少 1 個字" in n and "們" in n for n in done.notes)


def test_export_borrow_font_with_own_base(win, qtbot, tmp_path, monkeypatch):
    """進階：自己選底字型；沒有內建底字型也能輸出。補丁模式只放成品檔與字型。"""
    pytest.importorskip("fontTools")
    from galtl.tools import fontgen
    monkeypatch.setattr(fontgen, "BASE_DIR", tmp_path / "none")
    _charmap_repack(monkeypatch, {"這": "A"})
    src = tmp_path / "zh.ttf"
    fontgen.tiny_font({"這": 500, "A": 300}, src)
    win.project.options["font_name"] = "My Font"
    done = run_export(win, qtbot, monkeypatch, plan(tmp_path / "patch", mode="patch", base=(str(src), 0)))
    rel = tmp_path / "patch"
    assert (rel / "漢化字型" / "My Font.ttf").exists() and not (rel / "漢化字型" / "OFL.txt").exists()
    assert (rel / "s01.lines").exists() and not (rel / "s01.lines.bak").exists()
    assert not (rel / "game.exe").exists() and "覆蓋到遊戲資料夾" in done.how
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: errors.append(a[2]))
    win.export_game(plan=plan(tmp_path / "patch2", mode="patch")).wait()  # 沒有底字型又沒選：說明下一步
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert "進階" in errors[0]


def test_preset_guess_from_game_folder(tmp_path):
    from galtl.gui.app import preset_matches
    data = {"games": ["催眠日記", "催眠日記 特典CD"]}
    assert preset_matches("saiminnikki（催眠日記、催眠日記 特典CD）", data, tmp_path / "Game" / "催眠日記" / "特典CD")
    assert preset_matches("saiminnikki（…）", data, tmp_path / "SaiminNikki")
    assert not preset_matches("houkago（…）", {"games": ["放課後催眠倶樂部"]}, tmp_path / "SaiminNikki")


def test_close_saves_unsent_draft(win, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(1) or QMessageBox.Save)
    win.table.selectRow(0)
    win.editor.target.insertPlainText("打到一半")  # 還沒按 Enter、也沒換句
    win.close()
    assert asked and Project.load(win.project.root).entries[0].target == "打到一半"


def test_project_root_must_be_empty_and_outside_game(tmp_path):
    from galtl.gui.app import create_project, project_root_problem
    game = make_game(tmp_path)
    docs = tmp_path / "docs"
    (docs / "work").mkdir(parents=True)
    (docs / "work" / "mine.txt").write_text("使用者自己的檔案", encoding="utf-8")
    with pytest.raises(ValueError):
        create_project(game, docs, LinesEngine)
    assert (docs / "work" / "mine.txt").exists()  # 沒被清掉
    assert project_root_problem(game, game) and project_root_problem(game / "proj", game)
    assert project_root_problem(tmp_path / "new", game) is None
    p = create_project(game, tmp_path / "new", LinesEngine)
    assert project_root_problem(p.root, game) is None  # 已是專案：重新解包可以


def test_tasks_do_not_overlap(win, qtbot):
    import threading
    gate = threading.Event()
    t1 = win.run_task("慢工作", lambda step: gate.wait(5), lambda _: None)
    assert not win.export_act.isEnabled()  # 進度框被 Esc 關掉也不能再按打包
    assert win.run_task("第二個", lambda step: None, lambda _: None) is None
    gate.set()
    t1.wait()
    qtbot.waitUntil(win.export_act.isEnabled, timeout=2000)


def test_export_wizard_steps_and_defaults(win, qtbot, tmp_path):
    """第一次輸出：每一步都有預設的建議值，一路按「下一步」就能輸出；位置不能選遊戲或專案資料夾裡。"""
    from galtl.gui.export import ExportWizard
    win.project.entries[0].set_target("這是繁體", "測試")
    win.project.entries[1].status = "machine"
    wiz = ExportWizard(win.project, False, win)
    qtbot.addWidget(wiz)
    assert wiz.mode() == "normal" and any("不支援免轉區" in x.text() for x in wiz.stack.widget(0).findChildren(QLabel))
    assert not wiz.mode_adv.body.isVisible()  # 「只輸出補丁檔」收在進階
    wiz.next()
    assert wiz.src() == "zh-Hant" and wiz.out_btns["zh-Hant"].isChecked()
    wiz.next()
    assert "不用設定" in wiz.font_intro.text()
    wiz.next()
    game = Path(win.project.game_dir)
    assert wiz.dest.text() == str(game.parent / (game.name + "_CHT"))
    assert "機翻待校" in wiz.summary.text() and wiz.next_btn.text() == "開始輸出"
    wiz.dest.setText(str(game / "sub"))
    assert not wiz.next_btn.isEnabled() and "遊戲資料夾" in wiz.dest_note.text()
    wiz.dest.setText(str(win.project.root / "x"))
    assert not wiz.next_btn.isEnabled() and "專案資料夾" in wiz.dest_note.text()
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "a.txt").write_text("x")
    wiz.dest.setText(str(tmp_path / "used"))
    assert wiz.next_btn.isEnabled() and "不會刪除" in wiz.dest_note.text()
    wiz.go(0)
    wiz.mode_btns["patch"].setChecked(True)
    assert wiz.plan()["mode"] == "patch" and wiz.plan()["dest"] == tmp_path / "used"


def test_export_exclude_string_and_reextract_stops_on_save_error(win, qtbot, tmp_path, monkeypatch):
    win.project.options["export_exclude"] = "save"  # 表單沒加 [""] 時存成字串
    (Path(win.project.game_dir) / "save").mkdir()
    (Path(win.project.game_dir) / "save" / "s.sav").write_bytes(b"x")
    done = run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel"))
    assert any("略過" in n for n in done.notes)
    assert (tmp_path / "rel" / "s01.lines").exists() and not (tmp_path / "rel" / "save").exists()

    win.table.selectRow(0)
    win.editor.target.insertPlainText("沒存到")
    monkeypatch.setattr(win.project, "save", lambda: (_ for _ in ()).throw(OSError("磁碟滿")))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    assert win.reextract() is None
    assert win.project.entries[0].target == "沒存到"  # 記憶體裡的譯文沒被舊版換掉


def test_broken_preview_json_uses_defaults(win):
    (win.project.root / "preview.json").write_text('{"size": 3', encoding="utf-8")  # 寫到一半
    win.open_project(win.project.root)
    assert win.preview.settings["size"] == win.preview.DEFAULTS["size"]


def test_merge_mismatch_not_duplicated(win, qtbot, tmp_path):
    from galtl.gui.merge import MergeDialog
    other = Project.load(win.project.root)
    other.entries[0].source = "別的版本"
    other.entries[0].set_target("譯文", "A")
    other.export_translations(tmp_path / "a.galtr", "A")
    for _ in range(2):
        dlg = MergeDialog(win.project, win)
        qtbot.addWidget(dlg)
        dlg.add_pack(str(tmp_path / "a.galtr"))
        s = dlg.run_merge()
        dlg.reject()
    assert len(s.mismatched) == 1


def test_layout_presets_by_screen():
    from galtl.gui.app import LAYOUTS, pick_layout
    # 邏輯寬度（已扣系統縮放）→ 第幾組預設
    for width, want in ((1280, 0), (1366, 0), (1536, 1), (1600, 1), (1920, 2), (2048, 2),
                        (2560, 3), (3072, 3), (3840, 4)):
        assert pick_layout(width) is LAYOUTS[want], width


def test_user_layout_wins_and_reset(win, qtbot):
    from galtl.gui.app import COL_SOURCE, COL_SPEAKER, LAYOUTS
    win.show()
    win.resize(1600, 900)
    f = QFont(win.table.font())
    f.setPointSize(win.text_pt)
    for box in (win.editor.source, win.editor.target):  # 原文、譯文框至少兩行
        assert box.minimumHeight() >= 2 * QFontMetrics(f).lineSpacing() and box.height() >= box.minimumHeight()
    hh = win.table.horizontalHeader()
    qtbot.waitUntil(lambda: hh.sectionSize(COL_SPEAKER) < hh.sectionSize(COL_SOURCE))  # 說話人取窄
    hh.resizeSection(COL_SPEAKER, 77)  # 使用者拖欄寬
    win.zoom_text(3)
    win.close()
    w2 = MainWindow()
    qtbot.addWidget(w2)
    assert w2.table.horizontalHeader().sectionSize(COL_SPEAKER) == 77 and w2.text_pt == win.text_pt
    w2.reset_layout()
    assert w2.text_pt == w2.layout[6] and not QSettings("galtl", "gui").contains("layout/header")
    w2.choose_layout(LAYOUTS[4])  # 4K 100%：介面縮放 150% 下次生效，這次先放大字級頂著
    assert float(QSettings("galtl", "gui").value("ui_scale")) == 1.5 and w2.text_pt == 21
    assert QSettings("galtl", "gui").value("layout/preset") == LAYOUTS[4][0]


class CompatEngine(LinesEngine):
    compat_proxy = "winmm.dll"
    compat_ini = {"save": {"dirs": "UserData"}}


def _fake_compat(tmp_path, monkeypatch):
    from galtl.tools import compat, fontgen
    bins, base = tmp_path / "bin", tmp_path / "basefont"
    bins.mkdir()
    base.mkdir()
    (bins / "winmm.dll").write_bytes(b"dll")
    (bins / compat.LAUNCHER).write_bytes(b"launcher")
    (base / fontgen.BASE_FONT).write_bytes(b"noto")
    (base / fontgen.BASE_LICENSE).write_bytes(b"ofl")
    for suffix in ("J", "SC"):  # 圓體只建了日文與簡中：繁中要退回 Noto
        (base / f"GalTLRounded-{suffix}.otf").write_bytes(b"otf")
    (base / compat.ROUNDED_LICENSE).write_bytes(b"ofl")
    monkeypatch.setattr(compat, "BIN_DIR", bins)
    monkeypatch.setattr(fontgen, "BASE_DIR", base)
    return compat


def _tiny_font(path, chars, family="Tiny Test"):
    """只有 chars 這幾個字的 TrueType 字型（測缺字檢查用）。"""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    names = [".notdef", *(f"g{ord(c):x}" for c in chars)]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({ord(c): f"g{ord(c):x}" for c in chars})
    fb.setupGlyf({n: TTGlyphPen(None).glyph() for n in names})
    fb.setupHorizontalMetrics({n: (1000, 0) for n in names})
    fb.setupHorizontalHeader(ascent=880, descent=-120)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    fb.save(str(path))
    return path


def test_font_choices_and_missing_chars(tmp_path, monkeypatch):
    compat = _fake_compat(tmp_path, monkeypatch)
    base = tmp_path / "basefont"
    assert [c[0] for c in compat.font_choices("zh-Hans")] == ["GalTL 圓體（預設）"]  # 沒下載的不列
    (base / "Yozai-Medium.ttf").write_bytes(b"ttf")
    (base / "OFL-Yozai.txt").write_bytes(b"ofl")
    label, family, path, files = compat.font_choices("zh-Hans")[1]
    assert family == "Yozai Medium" and [f.name for f in files] == ["Yozai-Medium.ttf", "OFL-Yozai.txt"]
    font = _tiny_font(tmp_path / "own.ttf", "軟體")
    assert compat.font_family(font) == "Tiny Test"
    assert compat.missing_chars(font, ["軟體 OK", "軟件", "件\n"]) == {"件": 2, "O": 1, "K": 1}


def test_export_locale_free_multi_language(tmp_path, monkeypatch):
    import configparser
    compat = _fake_compat(tmp_path, monkeypatch)
    assert compat.available(CompatEngine) and not compat.available(LinesEngine)
    game, dest = tmp_path / "game", tmp_path / "dest"
    game.mkdir()
    (game / "Houkago.exe").write_bytes(b"x" * 100)
    (game / "Uninstaller.exe").write_bytes(b"x" * 500)  # 比較大也不能當主程式
    (game / "data01.arc").write_bytes(b"original")
    assert compat.main_exe(game).name == "Houkago.exe"
    projects = {}
    for lang in ("zh-Hant", "zh-Hans"):
        out = tmp_path / lang / "out"
        (tmp_path / lang / "font").mkdir(parents=True)
        out.mkdir()
        (out / "data01.arc").write_bytes(lang.encode())
        (out / "galtl_charmap.json").write_text("{}", encoding="utf-8")
        (tmp_path / lang / "font" / "GalTL Gothic.ttf").write_bytes(b"ttf")
        (tmp_path / lang / "font" / "安裝說明.txt").write_text("x", encoding="utf-8")  # 免轉區不需要安裝說明
        projects[lang] = out
    (tmp_path / "Xiaolai-Regular.ttf").write_bytes(b"xl")
    export_game(game, projects, dest, compat={"engine": CompatEngine, "mode": "multi",
                                              "fonts": {"zh-Hant": "GalTL Gothic"},
                                              "font_files": {"zh-Hans": [tmp_path / "Xiaolai-Regular.ttf"]}})
    assert (dest / "lang/zh-Hans/fonts/Xiaolai-Regular.ttf").read_bytes() == b"xl"  # 輸出時選的字型只給該語言
    assert (dest / "data01.arc").read_bytes() == b"original"  # 原版不覆蓋
    assert (dest / "lang/zh-Hant/data01.arc").read_bytes() == b"zh-Hant"
    assert (dest / "lang/zh-Hans/data01.arc").read_bytes() == b"zh-Hans"
    assert (dest / "lang/zh-Hant/galtl_charmap.json").is_file()
    assert (dest / "lang/zh-Hant/fonts/GalTL Gothic.ttf").is_file()
    assert not (dest / "漢化字型").exists() and not list(dest.rglob("安裝說明.txt"))
    assert (dest / "winmm.dll").read_bytes() == b"dll"
    assert {p.name for p in (dest / "fonts").iterdir()} == {
        "GalTLRounded-J.otf", "GalTLRounded-SC.otf", "OFL-ResourceHanRounded.txt", "NotoSansCJK-Regular.ttc", "OFL.txt"}
    assert {p.name for p in dest.glob("Houkago_*.exe")} == {"Houkago_CHT.exe", "Houkago_CHS.exe"}  # 日文用原版 exe
    assert (dest / "lang/zh-Hans/fonts/GalTL Gothic.ttf").is_file()
    raw = (dest / "galtl_locale.ini").read_bytes()
    assert raw[:2] == b"\xff\xfe"  # UTF-16LE + BOM：元件用 GetPrivateProfileStringW 讀
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read_string(raw.decode("utf-16"))
    assert ini["locale"]["codepage"] == "932" and ini["locale"]["lang"] == ""
    assert ini["launcher"]["exe"] == "Houkago.exe" and ini["save"]["dirs"] == "UserData"
    assert ini["fonts.zh-Hant"]["*"] == "GalTL Gothic"  # 專案的「遊戲用字型名稱」
    assert ini["fonts.zh-Hans"]["*"] == "GalTL Rounded SC"
    assert dict(ini["fonts.ja"]) == {"?": "GalTL Rounded J"}  # 日文：系統有原字型就照用

    single = tmp_path / "single"
    export_game(game, {"zh-Hans": projects["zh-Hans"]}, single, compat={"engine": CompatEngine, "mode": "single"})
    ini.read_string((single / "galtl_locale.ini").read_text(encoding="utf-16"))
    assert ini["locale"]["lang"] == "zh-Hans" and not list(single.glob("Houkago_*.exe"))


def test_export_wizard_locale_free(win, qtbot, tmp_path, monkeypatch):
    """支援免轉區時預設「繁簡雙語」；字型步驟每個語言一個字型選單；輸出放 lang/<語言>/ 並附相容元件。"""
    from galtl.gui.export import ExportWizard
    compat = _fake_compat(tmp_path, monkeypatch)
    monkeypatch.setattr(compat, "available", lambda cls: True)
    monkeypatch.setattr(LinesEngine, "compat_proxy", "winmm.dll", raising=False)
    (Path(win.project.game_dir) / "game.exe").write_bytes(b"exe")
    wiz = ExportWizard(win.project, True, win)
    qtbot.addWidget(wiz)
    assert wiz.mode() == "multi" and "（建議）" in wiz.mode_btns["multi"].text()
    wiz.next()
    wiz.next()
    assert set(wiz.picker.boxes) == {"zh-Hant", "zh-Hans"}
    wiz.go(0)
    wiz.mode_btns["single"].setChecked(True)
    wiz.go(2)
    assert set(wiz.picker.boxes) == {"zh-Hant"}  # 語言變了就換字型選單
    wiz.go(3)
    wiz.dest.setText(str(tmp_path / "rel"))
    p = wiz.plan()
    assert p["mode"] == "single" and p["fonts"]["zh-Hant"]
    done = run_export(win, qtbot, monkeypatch, p)
    assert (tmp_path / "rel" / "lang" / "zh-Hant" / "s01.lines").exists() and (tmp_path / "rel" / "winmm.dll").exists()
    assert "雙擊「game.exe」就是繁體中文" in done.how


def test_export_locale_free_engine_options_only_for_this_build(win, qtbot, tmp_path, monkeypatch):
    """引擎的 compat_options（KiriKiri 的 locale_free）只用在免轉區這次打包，不問、也不寫進專案。"""
    compat = _fake_compat(tmp_path, monkeypatch)
    monkeypatch.setattr(compat, "available", lambda cls: True)
    monkeypatch.setattr(LinesEngine, "compat_proxy", "winmm.dll", raising=False)
    monkeypatch.setattr(LinesEngine, "compat_options", {"demo_opt": True}, raising=False)
    seen = []
    orig = LinesEngine.repack
    monkeypatch.setattr(LinesEngine, "repack", lambda self, w, o: (seen.append(self.options.get("demo_opt")), orig(self, w, o)))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("不該再問"))
    (Path(win.project.game_dir) / "game.exe").write_bytes(b"exe")
    run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel", mode="multi", langs=["zh-Hant", "zh-Hans"]))
    assert seen == [True, True] and "demo_opt" not in win.project.options
    assert (tmp_path / "rel" / "lang" / "zh-Hans" / "s01.lines").exists()


def test_export_bilingual_converts_without_touching_project(win, qtbot, tmp_path, monkeypatch):
    """免轉區・繁簡雙語：精靈偵測出譯文是簡體並同步 target_lang，另一種由 OpenCC 轉換，各自打包放 lang/<語言>/。"""
    from galtl.gui.export import ExportWizard
    compat = _fake_compat(tmp_path, monkeypatch)
    monkeypatch.setattr(compat, "available", lambda cls: True)
    monkeypatch.setattr(LinesEngine, "compat_proxy", "winmm.dll", raising=False)
    win.project.options[LANG_KEY] = "zh-Hant"
    for e, t in zip(win.project.entries, ["软件\\n网络", "鼠标"]):
        e.set_target(t, "測試")
    (Path(win.project.game_dir) / "game.exe").write_bytes(b"exe")
    wiz = ExportWizard(win.project, True, win)
    qtbot.addWidget(wiz)
    assert wiz.src() == "zh-Hans"
    done = run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel", mode="multi", src=wiz.src(),
                                                     langs=wiz.langs()))
    rel = tmp_path / "rel"
    assert win.project.options[LANG_KEY] == "zh-Hans"
    assert (rel / "lang/zh-Hans/s01.lines").read_text(encoding="utf-8").splitlines()[:2] == ["软件\\n网络", "鼠标"]
    assert (rel / "lang/zh-Hant/s01.lines").read_text(encoding="utf-8").splitlines()[:2] == ["軟體\\n網路", "滑鼠"]
    assert [e.target for e in win.project.entries[:2]] == ["软件\\n网络", "鼠标"]  # 專案譯文不變
    assert {p.name for p in rel.glob("game_*.exe")} == {"game_CHT.exe", "game_CHS.exe"}
    assert (rel / "game.exe").read_bytes() == b"exe" and (rel / "winmm.dll").is_file()
    assert "game_CHT.exe" in done.how and any("自動轉換" in n for n in done.notes)


def test_export_single_language_converts(win, qtbot, tmp_path, monkeypatch):
    """一般輸出選了和譯文不同的語言：成品是轉換後的，只換字形時用詞不變。"""
    for e, t in zip(win.project.entries, ["軟體", "滑鼠"]):
        e.set_target(t, "測試")
    run_export(win, qtbot, monkeypatch, plan(tmp_path / "rel", langs=["zh-Hans"], idiom=False))
    assert win.project.options[LANG_KEY] == "zh-Hant"
    assert (tmp_path / "rel/s01.lines").read_text(encoding="utf-8").splitlines()[:2] == ["软体", "滑鼠"]
    assert not (tmp_path / "rel/lang").exists()


def test_compat_binaries_from_zip(tmp_path, monkeypatch):
    import tempfile as _tf
    import zipfile
    from galtl.tools import compat
    z = tmp_path / "compat_bin.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("winmm.dll", b"dll")
        zf.writestr(compat.LAUNCHER, b"launcher")
    monkeypatch.setattr(compat, "BIN_DIR", tmp_path / "missing")
    monkeypatch.setattr(compat, "BIN_ZIP", z)
    monkeypatch.setattr(_tf, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    assert compat.available(CompatEngine) and (compat.bin_dir() / "winmm.dll").read_bytes() == b"dll"


def test_compat_ini_keeps_engine_codepage(tmp_path):
    """KiriKiri 的 codepage=0（照系統 ACP）不能被工具預設的 932 蓋掉。"""
    import configparser
    from galtl.engines.kirikiri.engine import KiriKiriEngine
    from galtl.tools import compat
    game = tmp_path / "game"
    game.mkdir()
    (game / "saimin.exe").write_bytes(b"x")
    path = compat.write_ini(tmp_path, game, KiriKiriEngine, "zh-Hant", "multi")
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read(path, encoding="utf-16")
    assert ini["locale"]["codepage"] == "0" and ini["locale"]["redirect_w"] == "1"
    assert KiriKiriEngine.compat_proxy == "version.dll"


class FakeMt:
    """照 galtl.tools.mt 公開介面的假後端（Config、is_local 用真的）：每句譯成「譯」+原文，第一句回報一個檢查原因。"""
    from galtl.tools.mt import Cancelled, Config, home, is_local
    is_local, home = staticmethod(is_local), staticmethod(home)

    def __init__(self):
        self.state = "not_installed"
        self.cfg = None

    def Server(self, cfg):
        self.cfg = cfg
        return self

    def status(self):
        return {"state": self.state, "error": "", "log": ""}

    def start(self):
        self.state = "running"

    def stop(self):
        self.state = "stopped"

    def downloads(self, backend):
        return [{"name": "model.gguf", "size": 4_250_000_000, "url": "", "sha256": "", "kind": "model"}]

    def install(self, item, backend, progress, cancel):
        progress(1, 2)
        progress(2, 2)
        self.state = "stopped"

    def translate(self, project, entries, cfg, progress, cancel, encoding=None, redo=False):
        todo = [e for e in entries if e.status == "untranslated" or redo and e.status == "machine"]
        for i, e in enumerate(todo, 1):
            if cancel.is_set():
                raise self.Cancelled
            yield e, "譯" + e.source, ["殘留假名"] if i == 1 else []
            progress(i, len(todo))

    def apply(self, e, text, issues, model):
        if e.status not in ("untranslated", "machine"):
            return False
        e.meta["mt_issues"] = issues
        if text:  # 空譯文（服務錯誤等）只記原因
            e.target, e.status, e.translator = text, "machine", f"機翻：{model}"
        return True

    def check(self, e, text, glossary, encoding):
        return []


@pytest.fixture
def mt_win(win, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from galtl.tools.mt import Config
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.Accepted)
    Config().save()  # 不沿用其他測試的外部位址
    win.mt = FakeMt()
    return win


def test_auto_translate_marks_machine_and_confirm(mt_win, qtbot):
    from galtl.gui import mt as mtui
    win = mt_win
    win.scenes.setCurrentRow(0)
    win.table.clearSelection()
    win.model.setData(win.model.index(1, COL_TARGET), "人工譯文")
    win.mt.state = "stopped"  # 已下載、未啟動：翻譯時在背景啟動
    w = win.auto_translate()
    qtbot.waitUntil(lambda: w.isFinished() and not win.mt_bar.stop.isVisible(), timeout=5000)
    es = win.project.entries
    assert [e.status for e in es] == ["machine", "translated", "machine"]
    assert es[1].target == "人工譯文" and es[0].target == "譯" + es[0].source
    assert win.isWindowModified() and "完成" in win.mt_bar.label.text() and win.mt.state == "running"
    assert win.model.data(win.model.index(2, 4)) == "機翻待校"  # 不顯示模型名
    assert "機翻：" in win.model.data(win.model.index(2, 4), Qt.ToolTipRole)
    win.status_filter.setCurrentIndex(win.status_filter.findData(mtui.ISSUES_FILTER))
    assert [e.id for e in win.model.rows] == [es[0].id]
    assert win.model.data(win.model.index(0, 4)).startswith("⚠")
    win.confirm_targets([0])
    assert es[0].status == "translated" and es[0].meta[mtui.WAS_MACHINE].startswith("機翻")
    assert mtui.ISSUES not in es[0].meta and es[0].translator == settings.user_name()
    assert win.auto_translate() is None  # 全專案都有譯文了：沒有要翻的
    es[2].target, es[2].status = "", "untranslated"
    win.on_mt_result(es[2], "", ["服務錯誤"])  # 翻不出來：維持未翻譯，但標 ⚠ 與原因
    win.status_filter.setCurrentIndex(0)
    r = win.model.rows.index(es[2])
    assert es[2].status == "untranslated" and win.model.data(win.model.index(r, 4)).startswith("⚠ 未翻譯")
    assert "服務錯誤" in win.model.data(win.model.index(r, 4), Qt.ToolTipRole)


def test_auto_translate_warns_before_sending_to_external(mt_win):
    from galtl.tools.mt import Config
    Config(base_url="http://example.com/v1").save()
    assert mt_win.auto_translate() is None  # 警告框按了「否」（no_modal 回 Discard）
    assert all(e.status == "untranslated" for e in mt_win.project.entries)


def test_mt_settings_download_then_start(mt_win, qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog
    from galtl.tools.mt import Config
    picked = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: picked.append(a) or str(tmp_path / "D"))
    dlg = mt_win.mt_settings()
    assert "尚未選定" in dlg.where.text()
    assert "3.96 GB" in dlg.info.text()  # 4.25e9 位元組
    assert not dlg.download_btn.isHidden() and dlg.start_btn.isHidden()
    mt_win.mt.state = "not_installed"
    assert mt_win.auto_translate() is None  # 沒下載模型：提示先到設定下載
    dlg.download()  # 第一次下載前先選存放位置，然後開下載視窗
    assert len(picked) == 1 and Config.load().home == str(tmp_path / "D") and str(tmp_path / "D") in dlg.where.text()
    qtbot.waitUntil(lambda: not dlg.download_btn.isVisible() and not dlg.start_btn.isHidden(), timeout=5000)
    qtbot.waitUntil(lambda: mt_win.downloads.complete() and mt_win.dl_btn.isHidden(), timeout=5000)
    mt_win.downloads.hide()
    assert mt_win.show_downloads() is mt_win.downloads  # 從狀態列叫回來
    dlg.gpu.setCurrentIndex(1)
    dlg.start_btn.click()
    qtbot.waitUntil(lambda: "執行中" in dlg.status.text(), timeout=5000)
    assert mt_win.mt.cfg.backend == "vulkan"
    dlg.choose_gguf(str(tmp_path / "my-sakura.gguf"))  # 使用已下載的模型檔：模型名照檔名
    assert mt_win.mt.state == "stopped" and mt_win.mt.cfg.model_path.endswith("my-sakura.gguf")
    assert "自選" in dlg.where.text() and dlg.model.text() == "my-sakura"
    dlg.convert.setCurrentIndex(3)
    dlg.accept()
    cfg = Config.load()
    assert (cfg.convert, cfg.backend, cfg.model, cfg.home) == ("s2tw", "vulkan", "my-sakura", str(tmp_path / "D"))


def test_glossary_dialog(mt_win, tmp_path):
    from collections import Counter
    from galtl.gui import mt as mtui
    d = mtui.GlossaryDialog({"terms": [{"src": "先輩", "dst": "學長", "note": ""}]}, Counter({"綾": 3, "": 1}))
    d.add_names(["綾"])
    d.tables["names"].item(0, 1).setText("小綾")
    want = {"terms": [{"src": "先輩", "dst": "學長", "note": ""}], "names": [{"src": "綾", "dst": "小綾", "note": ""}]}
    assert d.glossary() == want
    d.export_csv(str(tmp_path / "g.csv"))
    d2 = mtui.GlossaryDialog({}, Counter())
    d2.import_csv(str(tmp_path / "g.csv"))
    assert d2.glossary() == want
    d2.filter("學長")
    assert not d2.tables["terms"].isRowHidden(0) and d2.tables["names"].isRowHidden(0)


def test_status_column_fits_translator_and_keeps_user_width(win, qtbot):
    from galtl.gui.app import COL_STATUS, NAME_MAX, status_text
    hh = win.table.horizontalHeader()
    narrow = hh.sectionSize(COL_STATUS)
    e = win.project.entries[0]
    e.set_target("譯", "機翻：sakura-7b-qwen2.5-v1.0")
    win.model.changed(e)
    win.refresh_translators()
    f = QFont(win.table.font())
    f.setPointSize(win.text_pt)
    line = status_text(e).split("\n")[1]
    assert line.endswith("…") and len(line) == NAME_MAX
    assert hh.sectionSize(COL_STATUS) >= QFontMetrics(f).horizontalAdvance(line) + 16 > narrow
    assert "機翻：sakura-7b-qwen2.5-v1.0" in win.model.data(win.model.index(0, COL_STATUS), Qt.ToolTipRole)
    win.show()
    hh.resizeSection(COL_STATUS, 61)  # 使用者自己拖過：之後不再自動改
    e.set_target("譯2", "另一位很長很長很長很長的譯者")
    win.refresh_translators()
    assert hh.sectionSize(COL_STATUS) == 61


def test_ui_language_simplified_converts_ui_not_data(qtbot, tmp_path):
    from galtl.gui import i18n
    from galtl.gui.app import COL_SPEAKER, COL_STATUS
    assert i18n.install(QApplication.instance(), i18n.HANS)
    try:
        w = open_win(qtbot, tmp_path)
        e = w.project.entries[0]
        e.speaker, e.note = "說話者", "備註資料"
        w.model.set_target(e, "這是譯文，檔案設定")  # 資料裡剛好有介面也有的詞
        w.show()
        w.table.selectRow(0)
        qtbot.waitUntil(lambda: w.isVisible())
        menus = [a.text() for a in w.menuBar().actions()]
        assert menus == ["文件", "编辑", "协作", "翻译", "查看", "说明"]  # 含用語轉換：檔案→文件、檢視→查看
        tb = [a.text() for a in w.findChildren(QToolBar)[0].actions()]
        assert "储存" in tb or "保存" in tb
        assert w.scenes.item(0).text() == "全部场景" and w.scenes.item(1).text() == "s01"
        assert w.status_filter.itemText(0) == "全部状态" and w.translator_filter.itemText(0) == "全部译者"
        assert w.model.headerData(COL_SPEAKER, Qt.Horizontal) == "说话人"
        assert w.model.data(w.model.index(0, COL_STATUS)).startswith("已翻译")
        w.statusBar().showMessage(f"已另存備份到 {tmp_path / '備份'}")
        assert w.statusBar().currentMessage() == f"已另存备份到 {tmp_path / '備份'}"  # 路徑不轉
        # 使用者資料原樣
        assert w.editor.target.toPlainText() == "這是譯文，檔案設定" and e.target == "這是譯文，檔案設定"
        assert w.model.data(w.model.index(0, COL_SPEAKER)) == "說話者" and e.note == "備註資料"
        assert w.model.data(w.model.index(0, 3)) == "這是譯文，檔案設定"
        assert settings.user_name() in w.model.data(w.model.index(0, COL_STATUS))
        w.close()
    finally:
        i18n.uninstall()
    from galtl.gui.app import STATUS_TEXT
    assert STATUS_TEXT["translated"] == "已翻譯"  # 還原，不影響其他測試


def test_ui_strings_catalog():
    from galtl.gui import i18n
    cat = i18n.collect()
    assert "儲存" in cat["literals"] and any(t.startswith("已另存備份到 ") for t in cat["templates"])
    tr = i18n.Converter(cat, lambda s: s.replace("備份", "备份").replace("儲存", "保存"))
    assert tr("儲存") == "保存" and tr("隨便的資料 儲存") == "隨便的資料 儲存"


class SlowDownloads:
    """假的 install：分 40 步「下載」，可被暫停；fail 裡的檔名第一次會失敗。"""
    from galtl.tools.mt import Cancelled

    def __init__(self, home):
        self.home_dir, self.fail, self.done = home, set(), []

    def home(self, cfg=None):
        return self.home_dir

    def install(self, item, backend, progress, cancel):
        import time
        if item["name"] in self.fail:
            self.fail.discard(item["name"])
            raise OSError("連線中斷")
        for i in range(1, 41):
            if cancel.is_set():
                raise self.Cancelled
            time.sleep(0.005)
            progress(i * 100, 4000)
        self.done.append(item["name"])


def test_download_window_pause_retry_cancel(qtbot, tmp_path):
    from galtl.gui import mt as mtui
    fake = SlowDownloads(tmp_path)
    fake.fail = {"b.zip"}
    items = [{"name": "a.gguf", "size": 4000, "kind": "model"}, {"name": "b.zip", "size": 0, "kind": "llama"}]
    w = mtui.DownloadWindow(fake, "cuda", items)
    qtbot.addWidget(w)
    finished = []
    w.on_done.append(lambda: finished.append(1))
    w.resume()
    qtbot.waitUntil(lambda: w.done_bytes[0] > 0)
    w.toggle_pause()  # 暫停：.part 由後端保留
    qtbot.waitUntil(lambda: not w.running() and w.states[0] == "已暫停")
    assert w.states[0] == "已暫停" and w.pause_btn.text() == "繼續" and "已暫停" in w.status_text()
    w.toggle_pause()  # 繼續
    qtbot.waitUntil(lambda: w.states[1].startswith("失敗"), timeout=5000)
    assert w.states[0] == "完成" and "連線中斷" in w.states[1] and not w.retry_btn.isHidden()
    assert w.table.item(0, 1).text() and w.table.cellWidget(0, 2).value() == 1000
    w.retry_btn.click()
    qtbot.waitUntil(lambda: w.complete(), timeout=5000)
    assert fake.done == ["a.gguf", "b.zip"]  # 重試從失敗的那一項接著下載，不重下已完成的
    assert finished == [1] and w.status_text() == "模型下載完成" and not w.cancel_btn.isEnabled()

    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "c.zip.part").write_bytes(b"x")
    w2 = mtui.DownloadWindow(fake, "cuda", [{"name": "c.zip", "size": 0, "kind": "llama"}])
    qtbot.addWidget(w2)
    w2.resume()
    w2.cancel_all()  # 取消：停止並刪掉暫存檔
    assert not (tmp_path / "downloads" / "c.zip.part").exists() and w2.states == ["已取消"]


def test_export_font_check_lists_missing_chars(tmp_path, monkeypatch):
    """用字型檔檢查譯文（轉換後的另一種中文也查），缺字列出字與句數。"""
    from galtl.gui.app import font_gaps
    font = _tiny_font(tmp_path / "own.ttf", "软件")
    gaps = font_gaps(["软件", "软"], {"zh-Hant": ("Tiny Test", font, [font]), "zh-Hans": ("Tiny Test", font, [font])},
                     "zh-Hans", False)
    assert gaps == ["繁體中文（Tiny Test）缺 1 個字：軟（2 句）"]
    assert font_gaps(["软件"], {"zh-Hant": ("GalTL Rounded TC", None, [])}, "zh-Hans", False) == []  # 系統字型查不了


def test_ui_language_download_window(qtbot, tmp_path):
    from galtl.gui import i18n
    from galtl.gui import mt as mtui
    assert i18n.install(QApplication.instance(), i18n.HANS)
    try:
        fake = SlowDownloads(tmp_path)
        fake.fail = {"b.zip"}
        w = mtui.DownloadWindow(fake, "cuda", [{"name": "b.zip", "size": 0, "kind": "llama"}])
        qtbot.addWidget(w)
        w.show()
        heads = [w.table.horizontalHeaderItem(i).text() for i in range(w.table.columnCount())]
        assert heads == ["文件", "大小", "进度", "速度", "剩余时间", "状态"]
        assert w.table.item(0, 1).text() == "大小未知" and w.table.item(0, 5).text() == "等待中"
        w.resume()
        # 執行緒結束後 state 訊號還在佇列裡，等畫面上的狀態而不是等執行緒
        qtbot.waitUntil(lambda: not w.running() and w.table.item(0, 5).text().startswith("失败"))
        assert w.table.item(0, 5).text() == "失败：連線中斷"  # 錯誤原因是資料，不轉
        assert w.retry_btn.text() == "重试" and w.windowTitle() == "下载自动翻译模型"
        assert w.status_text() == "模型下載失敗"  # 內部狀態仍是原文；顯示時才轉
        btn = QPushButton()
        btn.setText(w.status_text())  # 狀態列按鈕經 setter 轉換
        assert btn.text() == "模型下载失败"
    finally:
        i18n.uninstall()


def _closes(qtbot, w):
    """視窗要能用 Esc 與 close() 關掉（標題列關閉鈕走的就是 close()）。"""
    from PySide6.QtTest import QTest
    w.show()
    qtbot.waitExposed(w)
    QTest.keyClick(w, Qt.Key_Escape)
    assert not w.isVisible(), f"{type(w).__name__} 按 Esc 沒關"
    w.show()
    w.close()
    assert not w.isVisible(), f"{type(w).__name__} close() 後還看得到"


def test_every_window_can_close(win, qtbot, monkeypatch, tmp_path):
    from collections import Counter
    from galtl.gui import mt as mtui
    from galtl.gui.export import ExportDone, ExportWizard
    from galtl.gui.manual import show_help
    from galtl.gui.merge import MergeDialog
    win.mt = FakeMt()
    dialogs = [
        ExportDone(tmp_path, "雙擊遊戲", ["注意"], win),
        show_help(win, "export"),
        OptionsDialog(win.project.options, win),
        ExportWizard(win.project, False, win),
        OptionsDialog(win.project.options, win, {"demo": {"k": 1}}),
        MergeDialog(win.project, win),
        mtui.MtSettingsDialog(win.mt, win.mt, win.run_task, lambda *a: None, win),
        mtui.GlossaryDialog({}, Counter(), win),
        mtui.TranslateDialog("s01", 1, 3, win),
        mtui.DownloadWindow(SlowDownloads(tmp_path), "cuda", [{"name": "a.gguf", "size": 10, "kind": "model"}], win),
    ]
    for d in dialogs:
        _closes(qtbot, d)
    # 獨立預覽視窗：Esc 關掉就把畫布搬回去；主視窗關閉時也一併收掉
    win.preview.pop_act.setChecked(True)
    pop = win.preview.pop_win
    _closes(qtbot, pop)
    assert not win.preview.pop_act.isChecked()
    win.preview.pop_act.setChecked(True)
    pop = win.preview.pop_win
    win.close()
    assert not pop.isVisible() and not win.isVisible()


def test_file_menu_has_quit(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    quit_act = next(a for a in w.menuBar().actions()[0].menu().actions() if a.text() == "結束")
    quit_act.trigger()
    assert not w.isVisible()


def test_progress_dialog_explains_and_hides_and_close_waits(win, qtbot, monkeypatch):
    import threading
    win.show()
    gate = threading.Event()
    seen = []
    task = win.run_task("打包輸出", lambda step: (step("寫回", 0.5), gate.wait(5)), seen.append)
    dlg = win.task_dlg
    qtbot.waitUntil(lambda: "寫回" in dlg.labelText())
    assert "不能中途停止" in dlg.labelText()
    btn = dlg.findChild(QPushButton)
    assert btn.text() == "隱藏視窗"
    btn.click()
    assert not dlg.isVisible() and task.isRunning()  # 只是隱藏，工作照常進行
    # 這時關主視窗：不卡住，問要不要做完再關（預設回答 Yes 才會等）
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    win.close()
    assert asked and "不能中途停止" in asked[0] and win.isVisible() and win.quit_pending
    gate.set()
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=5000)
    assert seen


def test_cancellable_progress_dialog_has_cancel(win, qtbot):
    import threading
    gate = threading.Event()
    cancelled = []

    def run(step):
        while not gate.wait(0.02):
            step("試跑", None)

    task = win.run_task("嘗試解包", run, lambda r: None, cancel_text="取消", on_cancel=lambda: cancelled.append(1))
    dlg = win.task_dlg
    btn = dlg.findChild(QPushButton)
    assert btn.text() == "取消" and "不能中途停止" not in dlg.labelText()
    btn.click()
    qtbot.waitUntil(lambda: not task.isRunning(), timeout=3000)
    gate.set()
    qtbot.waitUntil(lambda: cancelled == [1])


def test_merge_dialog_close_while_loading_waits_without_freezing(win, qtbot, monkeypatch):
    import threading
    from galtl import collab as collab_mod
    from galtl.gui.merge import MergeDialog
    gate = threading.Event()
    monkeypatch.setattr(collab_mod, "from_game", lambda *a: gate.wait(5) and collab_mod.from_project(win.project.root, "C"))
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    dlg = MergeDialog(win.project, win)
    qtbot.addWidget(dlg)
    dlg.show()
    task = dlg.add_game(str(win.project.root), "C")
    dlg.reject()
    assert told and dlg.isVisible() and task.isRunning()  # 不卡住：說明原因，讀完再自動關
    gate.set()
    qtbot.waitUntil(lambda: not dlg.isVisible(), timeout=5000)


def test_ui_language_export_wizard_and_manual(win, qtbot, tmp_path):
    """新加的精靈、完成畫面、說明書在簡體介面也轉換（拼接的步驟列、說明內文都要轉）。"""
    from galtl.gui import i18n
    from galtl.gui.export import ExportDone, ExportWizard, how_to_play
    from galtl.gui.manual import HelpDialog
    assert i18n.install(QApplication.instance(), i18n.HANS)
    try:
        wiz = ExportWizard(win.project, True, win)
        qtbot.addWidget(wiz)
        wiz.show()
        assert "2. 译文语言" in wiz.steps.text() and wiz.mode_btns["multi"].text() == "免转区・繁简双语（建议）"
        wiz.go(2)
        assert wiz.title.text() == "3. 字体"
        done = ExportDone(tmp_path, how_to_play("normal", Path(win.project.game_dir), ["zh-Hant"], True),
                          ["還有 2 句是「機翻待校」，尚未人工校對"], win)
        qtbot.addWidget(done)
        done.show()
        texts = " ".join(lab.text() for lab in done.findChildren(QLabel))
        assert "请先安装" in texts and "还有 2 句是「机翻待校」" in texts
        h = HelpDialog()
        qtbot.addWidget(h)
        assert "输出成品" in h.view.toPlainText() and h.toc.item(0).text() == "开始：打开游戏"
    finally:
        i18n.uninstall()
