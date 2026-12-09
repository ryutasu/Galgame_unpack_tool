import json

import pytest

from galtl.project import Entry, Project, merge


def test_save_load_roundtrip(tmp_path):
    entries = [
        Entry("s01#0", "「おはよう」\n二行目", "「早安」", speaker="綾", scene="s01", meta={"off": 16}),
        Entry("s01#1", "地の文", scene="s01"),
        Entry("sub/s02#0", "選択肢", scene="sub/s02", status="reviewed", target="選項"),
    ]
    Project(tmp_path, "fake", "C:/game", {"key": "x"}, entries).save()

    assert sorted(p.name for p in (tmp_path / "text").iterdir()) == ["s01.jsonl", "sub_s02.jsonl"]
    raw = (tmp_path / "text" / "s01.jsonl").read_text(encoding="utf-8")
    assert "おはよう" in raw and raw.count("\n") == 2  # 一條一行、不轉義

    p = Project.load(tmp_path)
    assert (p.engine, p.game_dir, p.options) == ("fake", "C:/game", {"key": "x"})
    assert p.entries == entries


def test_save_removes_vanished_scene(tmp_path):
    Project(tmp_path, "fake", entries=[Entry("a#0", "x", scene="a"), Entry("b#0", "y", scene="b")]).save()
    Project(tmp_path, "fake", entries=[Entry("a#0", "x", scene="a")]).save()
    assert [p.name for p in (tmp_path / "text").iterdir()] == ["a.jsonl"]


def test_duplicate_id_rejected(tmp_path):
    with pytest.raises(ValueError, match="重複"):
        Project(tmp_path, "fake", entries=[Entry("a", "x"), Entry("a", "y")]).save()


def test_bad_status_rejected():
    with pytest.raises(ValueError):
        Entry("a", "x", status="done")


def test_load_reports_bad_line(tmp_path):
    Project(tmp_path, "fake", entries=[Entry("a#0", "x", scene="a")]).save()
    (tmp_path / "text" / "a.jsonl").write_text(json.dumps({"id": "a#1"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="a.jsonl:1"):
        Project.load(tmp_path)


def test_merge():
    old = [
        Entry("1", "same", "譯1", status="reviewed", note="n"),
        Entry("2", "old text", "譯2", status="translated"),
        Entry("gone", "x", "譯x"),
    ]
    new = [Entry("2", "new text"), Entry("1", "same"), Entry("3", "added")]
    got = {e.id: e for e in merge(old, new)}
    assert [e.id for e in merge(old, new)] == ["2", "1", "3"]
    assert (got["1"].target, got["1"].status, got["1"].note) == ("譯1", "reviewed", "n")
    assert (got["2"].source, got["2"].target, got["2"].status) == ("new text", "譯2", "stale")
    assert (got["3"].target, got["3"].status) == ("", "untranslated")
