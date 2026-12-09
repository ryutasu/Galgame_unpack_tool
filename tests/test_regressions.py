"""整體檢視（2026-12-09）找到的問題，各一個修前會失敗的測試。全部自製假資料。"""
import json

import pytest

from pathlib import Path

from galtl import collab, engine, settings
from galtl.project import Entry, Project, merge


class Lines(engine.Engine):
    """玩具引擎：*.lines 每行一句。"""
    name = "test-regress"

    @classmethod
    def detect(cls, game_dir):
        return 0.0

    def unpack(self, game_dir, work_dir):
        for f in Path(game_dir).glob("*.lines"):
            (Path(work_dir) / f.name).write_bytes(f.read_bytes())

    def extract(self, work_dir):
        return [Entry(f"{f.stem}#{i}", t, scene=f.stem) for f in sorted(Path(work_dir).glob("*.lines"))
                for i, t in enumerate(f.read_text(encoding="utf-8").splitlines())]

    def inject(self, work_dir, entries): ...
    def repack(self, work_dir, out_dir): ...
    def verify(self, work_dir): return []

C = {"author": "甲", "time": "2026-01-01T00:00:00Z", "text": "留言"}


def test_reextract_keeps_collab_fields():
    old = [Entry("a", "原", "譯", translator="甲", updated="2026-01-01T00:00:00Z", assignee="乙", comments=[C]),
           Entry("b", "原2", comments=[C])]
    got = merge(old, [Entry("a", "原"), Entry("b", "原2")])
    assert (got[0].translator, got[0].updated, got[0].assignee, got[0].comments) == \
        ("甲", "2026-01-01T00:00:00Z", "乙", [C])
    assert got[1].comments == [C]  # 沒譯文的留言也要留


def test_create_project_keeps_members(tmp_path):
    create_project = pytest.importorskip("galtl.gui.app", exc_type=ImportError).create_project
    game = tmp_path / "game"
    game.mkdir()
    (game / "s.lines").write_text("一\n", encoding="utf-8")
    p = create_project(game, tmp_path / "p", Lines)
    p.members = ["甲", "乙"]
    p.save()
    assert create_project(game, tmp_path / "p", Lines).members == ["甲", "乙"]


@pytest.mark.parametrize("ch", [" ", " ", "\x85"])
def test_line_separators_in_text_survive_reload(tmp_path, ch):
    Project(tmp_path, "x", entries=[Entry("a", "原", f"一{ch}二", scene="s")]).save()
    assert Project.load(tmp_path).entries[0].target == f"一{ch}二"


def test_bad_status_in_translation_pack_does_not_break_project(tmp_path):
    p = Project(tmp_path / "m", "x", entries=[Entry("a", "原")])
    p.save()
    pack = tmp_path / "p.galtr"
    pack.write_text(json.dumps({"kind": "galtl-translations", "entries": [
        {"id": "a", "target": "譯", "status": "done", "source_hash": collab.source_hash("原")}]}), encoding="utf-8")
    collab.merge_many(p, [collab.from_translations(pack)])
    p.save()
    assert Project.load(tmp_path / "m").entries[0].status == "translated"


def test_bgi_ships_charmap_for_merge():
    from galtl.engines.bgi.engine import BgiEngine
    assert "galtl_charmap.json" not in BgiEngine.out_extras


def test_import_csv_without_status_keeps_status(tmp_path):
    p = Project(tmp_path, "x", entries=[Entry("a", "原", "譯", status="reviewed", note="備註"),
                                        Entry("b", "原2", "譯2", status="stale")])
    (tmp_path / "t.csv").write_text("id,target,note\na,譯,\nb,譯2,x\n", encoding="utf-8")
    p.import_csv(tmp_path / "t.csv")
    assert [(e.status, e.note) for e in p.entries] == [("reviewed", ""), ("stale", "x")]


def test_save_refuses_empty_over_existing(tmp_path):
    Project(tmp_path, "x", entries=[Entry("a", "原", scene="s")]).save()
    with pytest.raises(ValueError, match="沒有任何條目"):
        Project(tmp_path, "x", entries=[]).save()
    assert Project.load(tmp_path).entries
    Project(tmp_path / "new", "x", entries=[]).save()  # 全新空專案仍可存


def test_corrupt_settings_file_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("GALTL_CONFIG_DIR", str(tmp_path))
    (tmp_path / "settings.json").write_text("{壞掉", encoding="utf-8")
    assert settings.user_name() == ""


def test_scenes_differing_only_by_case_share_one_file(tmp_path):
    p = Project(tmp_path, "x", entries=[Entry("a", "一", "譯一", scene="Ending"),
                                        Entry("b", "二", "譯二", scene="ending")])
    p.save()
    assert len(list((tmp_path / "text").glob("*.jsonl"))) == 1  # Windows 上兩檔會互相覆蓋
    assert {e.id for e in Project.load(tmp_path).entries} == {"a", "b"}


def test_bad_charmap_reports_clearly(tmp_path):
    engine.register(Lines)
    try:
        game = tmp_path / "g"
        game.mkdir()
        (game / "s.lines").write_text("一\n", encoding="utf-8")
        (game / "galtl_charmap.json").write_text('{"简": "褜褜"}', encoding="utf-8")
        main = Project(tmp_path / "m", "test-regress", entries=[Entry("s#0", "一", scene="s")])
        with pytest.raises(ValueError, match="借字表格式錯誤"):
            collab.from_game(main, game, "丙")
    finally:
        engine._REGISTRY.pop("test-regress", None)
