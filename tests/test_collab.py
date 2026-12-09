"""多人協作：協作欄位、多份專案合併、譯文包、漢化版遊戲抽取、輸出穩定。全部用自製假資料。"""
import json

import pytest

from galtl import settings
from pathlib import Path
from galtl.project import Entry, Project


def E(id, target="", **kw):
    return Entry(id, kw.pop("source", f"原文{id}"), target, scene=kw.pop("scene", "s"), **kw)


def test_old_project_without_collab_fields_loads(tmp_path):
    (tmp_path / "text").mkdir()
    (tmp_path / "project.json").write_text('{"format": 1, "engine": "fake"}', encoding="utf-8")
    (tmp_path / "text" / "s.jsonl").write_text(
        '{"id": "a", "source": "あ", "target": "啊", "speaker": "", "scene": "s", '
        '"status": "translated", "note": "", "meta": {}}\n', encoding="utf-8")
    p = Project.load(tmp_path)
    e = p.entries[0]
    assert (e.translator, e.updated, e.assignee, e.comments) == ("", "", "", [])
    assert p.members == []
    p.save()
    assert Project.load(tmp_path).entries == [e]


def test_set_target_and_comment():
    e = E("a")
    assert e.set_target("譯", "小明")
    assert (e.status, e.translator) == ("translated", "小明") and e.updated.endswith("Z")
    e.status = "reviewed"
    assert not e.set_target("譯", "小華")  # 沒變就不改 translator，也不動 reviewed
    assert (e.status, e.translator) == ("reviewed", "小明")
    e.add_comment("小華", "語氣再軟一點")
    assert e.comments[0]["author"] == "小華"


def test_output_is_byte_stable(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    Project(a, "fake", entries=[E("1", meta={"x": 1, "y": {"q": 1, "p": 2}})]).save()
    Project(b, "fake", entries=[E("1", meta={"y": {"p": 2, "q": 1}, "x": 1})]).save()
    for f in ("project.json", "text/s.jsonl"):
        assert (a / f).read_bytes() == (b / f).read_bytes()
    before = (a / "text/s.jsonl").read_bytes()
    Project.load(a).save()  # 讀了再存不變
    assert (a / "text/s.jsonl").read_bytes() == before
    assert b"\r" not in before


from galtl import engine
from galtl.collab import (MergeSession, from_game, from_project, from_translations,
                          merge_many, session_path)


def _main(tmp_path, *entries, name="main", **kw):
    p = Project(tmp_path / name, "fake", entries=list(entries), **kw)
    p.save()
    return p


def test_merge_many_adopts_agrees_and_conflicts(tmp_path):
    main = _main(tmp_path, E("1"), E("2"), E("3", "組長譯"), E("4"), E("5"), E("6"))
    a = _main(tmp_path, E("1", "甲譯", translator="甲", updated="2026-01-01T00:00:00Z"),
              E("2", "同譯", translator="甲"), E("3", "甲譯3", translator="甲"),
              E("4", "甲譯4", translator="甲", status="reviewed", updated="2026-01-01T00:00:00Z"),
              E("5", source="甲重新抽取的原文", target="甲譯5"),
              E("6", comments=[{"author": "甲", "time": "2026-01-02T00:00:00Z", "text": "這句待查"}]),
              E("9", "主專案沒有"), name="a")
    b = _main(tmp_path, E("2", "同譯", translator="乙", status="reviewed"),
              E("4", "乙譯4", translator="乙", updated="2026-02-01T00:00:00Z"), name="b")
    s = merge_many(main, [from_project(a.root), from_project(b.root)])
    got = {e.id: e for e in main.entries}
    assert (got["1"].target, got["1"].translator, got["1"].status) == ("甲譯", "甲", "translated")
    assert (got["2"].target, got["2"].translator, got["2"].status) == ("同譯", "乙", "reviewed")
    assert s.adopted == 2
    assert got["3"].target == "組長譯" and got["4"].target == ""  # 衝突時主專案不動
    assert {c.id: [k.target for k in c.candidates] for c in s.conflicts} == \
        {"3": ["組長譯", "甲譯3"], "4": ["甲譯4", "乙譯4"]}
    assert [(m.id, m.origin) for m in s.mismatched] == [("5", "a")] and got["5"].target == ""
    assert got["6"].comments[0]["text"] == "這句待查"
    assert s.unknown == {"a": ["9"], "b": []}


def test_resolve_strategies_apply_and_resume(tmp_path):
    main = _main(tmp_path, E("1"), E("2"), E("3"))
    a = _main(tmp_path, E("1", "甲1", translator="甲", status="reviewed", updated="2026-01-01T00:00:00Z"),
              E("2", "甲2", translator="甲", updated="2026-03-01T00:00:00Z"),
              E("3", "甲3", translator="甲"), name="a")
    b = _main(tmp_path, E("1", "乙1", translator="乙", updated="2026-02-01T00:00:00Z"),
              E("2", "乙2", translator="乙", updated="2026-01-01T00:00:00Z"),
              E("3", "乙3", translator="乙"), name="b")
    s = merge_many(main, [from_project(a.root), from_project(b.root)])
    assert len(s.conflicts) == 3
    assert s.resolve("reviewed") == 1            # 1 → 甲1
    assert s.resolve("newest") == 1              # 2 → 甲2（3 沒有時間，維持未決）
    s.save(session_path(main))                   # 合併到一半先存
    s = MergeSession.load(session_path(main))
    assert [c.resolved for c in s.conflicts] == [True, True, False]
    s.conflicts[2].custom = "組長改寫"
    assert s.apply(main.entries, "組長") == 3 and s.conflicts == []
    got = {e.id: e for e in main.entries}
    assert [got[i].target for i in "123"] == ["甲1", "甲2", "組長改寫"]
    assert (got["1"].status, got["3"].translator) == ("reviewed", "組長")
    with pytest.raises(ValueError):
        s.resolve("bogus")


def test_resolve_by_translator(tmp_path):
    main = _main(tmp_path, E("1"))
    a = _main(tmp_path, E("1", "甲", translator="甲"), name="a")
    b = _main(tmp_path, E("1", "乙", translator="乙"), name="b")
    s = merge_many(main, [from_project(a.root), from_project(b.root)])
    assert s.resolve("translator:乙") == 1
    s.apply(main.entries, "組長")
    assert main.entries[0].target == "乙"


def test_translation_pack(tmp_path):
    member = _main(tmp_path, E("1", "譯1", translator="甲"), E("2"), E("3", source="不同原文", target="譯3"),
                   name="member")
    pack = tmp_path / "甲.galtr"
    assert member.export_translations(pack, "甲") == 2
    assert "原文1" not in pack.read_text(encoding="utf-8")  # 只帶雜湊，不帶原文
    main = _main(tmp_path, E("1"), E("2"), E("3"))
    src = from_translations(pack)
    assert src.name == "甲"
    s = merge_many(main, [src])
    assert main.entries[0].target == "譯1" and [m.id for m in s.mismatched] == ["3"]


class OffsetEngine(engine.Engine):
    """玩具引擎：id 含位元組偏移，回寫譯文後 id 會變（模擬 BGI 字串池）。"""
    name = "test-offset"

    @classmethod
    def detect(cls, game_dir):
        return 0.0

    def unpack(self, game_dir, work_dir):
        for f in Path(game_dir).glob("*.lines"):
            (Path(work_dir) / f.name).write_bytes(f.read_bytes())

    def extract(self, work_dir):
        out = []
        for f in sorted(Path(work_dir).glob("*.lines")):
            off = 0
            for line in f.read_text(encoding="utf-8").splitlines():
                out.append(Entry(f"{f.stem}#{off}", line, scene=f.stem))
                off += len(line.encode("utf-8")) + 1
        return out

    def inject(self, work_dir, entries): ...
    def repack(self, work_dir, out_dir): ...
    def verify(self, work_dir): return []


def test_from_packed_game(tmp_path):
    engine.register(OffsetEngine)
    try:
        game = tmp_path / "orig"
        game.mkdir()
        (game / "s1.lines").write_text("おはよう\nさようなら\n", encoding="utf-8")
        (game / "s2.lines").write_text("一\n二\n", encoding="utf-8")
        eng = OffsetEngine()
        main = Project(tmp_path / "main", "test-offset", options={"charmap": {"简": "褜"}})
        main.entries = eng.extract(game)
        main.save()

        packed = tmp_path / "packed"   # 組員打包好的漢化版：s1 譯了一句（含借字），s2 多一行對不上
        packed.mkdir()
        (packed / "s1.lines").write_text("褜單的早安\nさようなら\n", encoding="utf-8")
        (packed / "s2.lines").write_text("一\n二\n三\n", encoding="utf-8")
        src = from_game(main, packed, "丙")
        assert src.unaligned == ["s2"]
        s = merge_many(main, [src])
        assert s.adopted == 1
        assert (main.entries[0].id, main.entries[0].target, main.entries[0].translator) == \
            ("s1#0", "简單的早安", "丙")
        assert main.entries[1].target == ""   # 和原文一樣 = 沒翻
        assert s.unaligned == {"丙": ["s2"]}
    finally:
        engine._REGISTRY.pop("test-offset", None)


def test_user_name_is_local_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("GALTL_CONFIG_DIR", str(tmp_path / "cfg"))
    assert settings.user_name() == ""
    settings.set_user_name(" 小明 ")
    assert settings.user_name() == "小明"
    assert (tmp_path / "cfg" / "settings.json").exists()
