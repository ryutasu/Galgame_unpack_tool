"""遊戲診斷與自動試跑：全部用自製假檔案與假引擎，不含遊戲資料。"""
import struct
from pathlib import Path

import pytest

from galtl import diagnose, engine
from galtl.engine import Engine
from galtl.project import Entry


def fake_exe(path: Path, section=b"UPX0", product="Demo Engine"):
    pe = 0x40
    data = bytearray(b"MZ" + bytes(pe - 2))
    struct.pack_into("<I", data, 0x3C, pe)
    data += b"PE\0\0" + struct.pack("<HH", 0x14C, 1) + bytes(12) + struct.pack("<H", 0) + bytes(2)
    data += section.ljust(8, b"\0") + bytes(32)
    data += "ProductName".encode("utf-16-le") + b"\0\0" + product.encode("utf-16-le") + b"\0\0"
    path.write_bytes(bytes(data))


def make_unknown_game(tmp_path):
    game = tmp_path / "game"
    (game / "Demo_Data").mkdir(parents=True)
    fake_exe(game / "Demo.exe")
    (game / "data.xp3").write_bytes(b"XP3\r\n \n\x1a\x8bg\x01" + bytes(100))
    (game / "ysbin.ypf").write_bytes(b"YPF\0" + struct.pack("<I", 479) + bytes(100))
    (game / "data0.pack").write_bytes(bytes(5000) + b"FilePackVer3.1" + bytes(14))
    (game / "Demo_Data" / "mainData").write_bytes(bytes(20) + b"5.0.4f1" + bytes(10))
    (game / "story.ks").write_bytes("秘密の台詞です".encode("cp932") * 1000)  # 明文劇本：檔頭也不能進報告
    return game


def test_scan_signatures_exe_and_no_script_text(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "engines", lambda: {})
    game = make_unknown_game(tmp_path)
    r = diagnose.diagnose(game)
    text = r.text()
    for want in ("XP3 封包", "YPF 封包 版本 479", "FilePackVer3.1", "Unity 資料 5.0.4f1", "*_Data 資料夾",
                 "32 位元", "加殼跡象：UPX", "ProductName=Demo Engine", "沒有引擎認得"):
        assert want in text, want
    assert "秘密" not in text and "story.ks" in text
    assert "e7 a7" not in text.split("story.ks")[1].splitlines()[0]  # 明文檔不附檔頭
    out = tmp_path / "diag.txt"
    out.write_text(text, encoding="utf-8")
    assert out.read_text(encoding="utf-8").startswith("YumeTrans 遊戲診斷")


@pytest.mark.parametrize("err, cat", [
    (ValueError("找不到金鑰"), "加密金鑰找不到"),
    (ValueError("不支援的封包版本 5"), "不認得的封包或腳本版本"),
    (ValueError("請選設定檔"), "腳本語法沒有對應的設定檔"),
    (FileNotFoundError("x"), "找不到劇本檔"),
    (UnicodeDecodeError("cp932", b"\x80", 0, 1, "bad"), "文字編碼不符"),
    (RuntimeError("boom"), "其他錯誤"),
])
def test_classify(err, cat):
    assert diagnose.classify(err)[0] == cat


class Broken(Engine):
    name, title = "t-broken", "壞掉的引擎"

    @classmethod
    def detect(cls, game_dir):
        return 0.3 if (Path(game_dir) / "data.xp3").exists() else 0.0

    def unpack(self, game_dir, work_dir):
        raise ValueError("不支援的封包版本")

    def extract(self, work_dir):
        return []

    inject = repack = verify = lambda *a: None


class NeedsPreset(Broken):
    """detect 0 分，但 YPF 簽章指向它；不用設定檔時抽不到，設定檔 good 才抽得到。"""
    name, title = "t-yuris", "YU-RIS 測試"

    @classmethod
    def detect(cls, game_dir):
        return 0.0

    @classmethod
    def presets(cls):
        return {"bad": {"n": 0}, "good": {"n": 3}}

    def unpack(self, game_dir, work_dir):
        (Path(work_dir) / "unpacked").write_text("x")

    def extract(self, work_dir):
        return [Entry(f"s#{i}", "src", speaker="A") for i in range(self.options.get("n", 0))]


@pytest.fixture
def fakes(monkeypatch):
    found = {c.name: c for c in (Broken, NeedsPreset)}
    monkeypatch.setattr(engine, "engines", lambda: found)
    monkeypatch.setattr(engine, "get", lambda name: found[name])


def test_try_engines_picks_working_preset_and_cleans(tmp_path, fakes):
    game = make_unknown_game(tmp_path)
    assert diagnose.candidates(game) == [Broken, NeedsPreset]  # 分數 > 0 的在前，簽章指向的接著
    scratch = tmp_path / "scratch"
    best, attempts = diagnose.try_engines(game, scratch)
    cls, opts, work, a = best
    assert cls is NeedsPreset and opts == {"n": 3} and a.preset == "good" and a.entries == 3
    assert (work / "unpacked").exists() and [p.name for p in scratch.iterdir()] == [work.name]
    lines = [x.line() for x in attempts]
    assert "壞掉的引擎（不用設定檔）：解包失敗，ValueError: 不支援的封包版本" in lines
    assert any("抽出 0 條" in x for x in lines)


def test_try_engines_all_fail_report_and_cancel(tmp_path, fakes, monkeypatch):
    game = make_unknown_game(tmp_path)
    monkeypatch.setattr(NeedsPreset, "presets", classmethod(lambda cls: {}))
    best, attempts = diagnose.try_engines(game, tmp_path / "scratch")
    assert best is None and not list((tmp_path / "scratch").iterdir())
    r = diagnose.diagnose(game, "試跑", attempts=attempts)
    assert "實際試跑" in r.summary() and "解包失敗" in r.summary() and "每個候選引擎都試過" in r.summary()

    class Stop(Exception):
        pass

    def step(*a):
        raise Stop
    with pytest.raises(Stop):
        diagnose.try_engines(game, tmp_path / "s2", step, stop=(Stop,))


class Voiced(NeedsPreset):
    def resource(self, work_dir, name):
        return None


def test_check_entries():
    eng = Voiced({"n": 1})
    assert "抽出 0 條" in diagnose.check_entries([], eng, ".")[0]
    many = [Entry(f"s#{i}", "src", meta={"voice": f"v{i}"}) for i in range(150)]
    issues = diagnose.check_entries(many, eng, ".")
    assert any("說話人" in i for i in issues) and any("找不到音檔" in i for i in issues)
    assert not any("設定檔" in i for i in issues)  # 用了設定檔的鍵
    assert any("沒選遊戲設定檔" in i for i in diagnose.check_entries(many, Voiced({}), "."))


# ---- 介面：自動試跑與診斷對話框 ----

def gui(monkeypatch, tmp_path):
    import os
    import tempfile
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
    os.environ["GALTL_CONFIG_DIR"] = tempfile.mkdtemp()
    pytest.importorskip("PySide6")
    pytest.importorskip("pytestqt")
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    from galtl.gui import app
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))  # 譯者名稱
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    shown, infos = [], []
    monkeypatch.setattr(app, "show_report", lambda parent, r, *a, **k: shown.append(r))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Discard)  # 關窗時不問存檔
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: pytest.fail(f"錯誤對話框：{a[2]}"))
    return app, shown, infos


def test_auto_project_builds_with_best_attempt(qtbot, tmp_path, monkeypatch, fakes):
    app, shown, infos = gui(monkeypatch, tmp_path)
    w = app.MainWindow()
    qtbot.addWidget(w)
    game = make_unknown_game(tmp_path)
    task = w.auto_project(game, tmp_path / "proj")
    qtbot.waitUntil(lambda: w.project is not None or bool(shown), timeout=5000)
    assert w.project.engine == "t-yuris" and w.project.options == {"n": 3} and len(w.project.entries) == 3
    assert (tmp_path / "proj" / "work" / "unpacked").exists() and not (tmp_path / "proj" / app.TRY_DIR).exists()
    qtbot.waitUntil(lambda: bool(infos), timeout=2000)
    assert "YU-RIS 測試" in infos[0] and "good" in infos[0] and "壞掉的引擎" in infos[0]
    task.wait()


def test_auto_project_all_fail_shows_diagnosis(qtbot, tmp_path, monkeypatch, fakes):
    app, shown, infos = gui(monkeypatch, tmp_path)
    monkeypatch.setattr(NeedsPreset, "presets", classmethod(lambda cls: {}))
    w = app.MainWindow()
    qtbot.addWidget(w)
    game = make_unknown_game(tmp_path)
    w.auto_project(game, tmp_path / "proj")
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert w.project is None and shown[0].attempts and not (tmp_path / "proj" / app.TRY_DIR).exists()


def test_new_project_failure_and_no_candidates_show_diagnosis(qtbot, tmp_path, monkeypatch, fakes):
    app, shown, infos = gui(monkeypatch, tmp_path)
    w = app.MainWindow()
    qtbot.addWidget(w)
    game = make_unknown_game(tmp_path)
    w.new_project(game, tmp_path / "proj", Broken)
    qtbot.waitUntil(lambda: bool(shown), timeout=5000)
    assert shown[0].stage == "解包" and shown[0].category == "不認得的封包或腳本版本"
    monkeypatch.setattr(engine, "engines", lambda: {})
    w.auto_project(game, tmp_path / "proj2")
    assert len(shown) == 2 and shown[1].category == "沒有引擎認得"


def test_save_report(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("pytestqt")
    from galtl.gui.diagnose import save_report
    monkeypatch.setattr(engine, "engines", lambda: {})
    path = save_report(None, diagnose.diagnose(make_unknown_game(tmp_path)), str(tmp_path / "d.txt"))
    assert "沒有引擎認得" in path.read_text(encoding="utf-8")
