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


def test_save_keeps_rotating_backups(tmp_path, monkeypatch):
    from galtl import project
    monkeypatch.setattr(project, "BACKUP_INTERVAL", 0)
    p = Project(tmp_path, "fake", entries=[Entry("a#0", "x", scene="a")])
    p.save()
    assert not (tmp_path / ".backup").exists()  # 第一次儲存沒有舊版可備份
    for i in range(project.BACKUPS + 2):
        p.entries[0].target = f"v{i}"
        p.save()
    baks = sorted(d for d in (tmp_path / ".backup").iterdir() if d.is_dir())
    assert len(baks) == project.BACKUPS
    assert (tmp_path / ".backup" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    last = Project.load(baks[-1])
    assert last.entries[0].target == f"v{project.BACKUPS}"  # 最新備份 = 上一次儲存的內容
    assert Project.load(tmp_path).entries[0].target == f"v{project.BACKUPS + 1}"


def test_csv_roundtrip(tmp_path):
    entries = [Entry("s#0", "「あ、\"はい\"」\n改行", speaker="綾", scene="s"),
               Entry("s#1", "二", scene="s"),
               Entry("s#2", "三", "舊譯", scene="s", status="reviewed")]
    p = Project(tmp_path / "p", "fake", entries=entries)
    p.export_csv(tmp_path / "t.csv")
    assert (tmp_path / "t.csv").read_bytes().startswith(b"\xef\xbb\xbf")  # Excel 認得 UTF-8

    import csv
    with open(tmp_path / "t.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["source"] == "「あ、\"はい\"」\n改行"
    rows[0]["target"] = "「啊，『好』」\n換行"
    rows[1]["status"] = ""             # 沒填譯文、狀態空白 → untranslated
    rows[2]["target"], rows[2]["status"] = "新譯", "bogus"
    rows.append({"id": "nope", "target": "x"})
    with open(tmp_path / "t.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    assert p.import_csv(tmp_path / "t.csv") == ["nope"]
    assert (p.entries[0].target, p.entries[0].status) == ("「啊，『好』」\n換行", "translated")
    assert p.entries[1].status == "untranslated"
    assert (p.entries[2].target, p.entries[2].status) == ("新譯", "translated")
    assert p.entries[0].source == "「あ、\"はい\"」\n改行"


def test_csv_import_requires_columns(tmp_path):
    (tmp_path / "bad.csv").write_text("id,text\na,b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="id 與 target"):
        Project(tmp_path, "fake").import_csv(tmp_path / "bad.csv")


def test_backup_interval(tmp_path):
    import os
    import time
    from galtl import project
    p = Project(tmp_path, "fake", entries=[Entry("a#0", "x", scene="a")])
    for _ in range(3):
        p.save()  # 自動儲存連發：只在第二次存時留一份備份
    bak = tmp_path / ".backup"
    dirs = [d for d in bak.iterdir() if d.is_dir()]
    assert len(dirs) == 1
    old = time.time() - project.BACKUP_INTERVAL - 1
    os.utime(dirs[0], (old, old))
    p.save()
    assert len([d for d in bak.iterdir() if d.is_dir()]) == 2
