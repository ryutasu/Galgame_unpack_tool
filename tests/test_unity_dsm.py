"""Unity 自製腳本（data.dsm）：用自製假資料走完 detect → unpack → extract → inject → repack → verify。"""
from pathlib import Path

import pytest

from galtl import engine
from galtl.engines.unity_dsm import engine as ud

KEY = {"password": "pw", "salt": "salt-1234", "iterations": 1000}
SCRIPT = "\r\n".join([
    ";//註解",
    "",
    '[BG g="bg01" rule="sita"]',
    '[OnName num="アイ"]',
    "[pv s=v001]",
    "こんにちは",
    "[cpg1]",
    "*sel",
    "旁白一句",
    "[cpg]",
    "[SQ]",
    '[link target="*a"]',
    "選ぶA",
    '[link target="*b"]',
    "選ぶB",
    "[s]",
    "*a",
    '[OnName num="アイ"]',
    "おわり",
])
NAMES = "アイ 255 0 0\r\nその他 250 250 250\r\n"


def make_game(root: Path, key=KEY, txt=False) -> Path:
    gm = root / "game" / "GameMaterial"
    (gm / "system").mkdir(parents=True)
    (gm / "system" / "name").write_bytes(NAMES.encode())
    (gm / "bgimage").mkdir()
    (gm / "bgimage" / "bg01.psm").write_bytes(bytes([(0x89 + 100) & 0xFF]) + b"PNG\r\n")
    if txt:
        (gm / "data.txt").write_bytes(ud.BOM + SCRIPT.encode())
    else:
        (gm / "data.dsm").write_bytes(ud.encrypt(SCRIPT.encode(), key, {"head": ud.BOM.hex(), "tail": "0d0a"}))
    managed = root / "game" / "Game_Data" / "Managed"
    managed.mkdir(parents=True)
    (managed / "Assembly-CSharp.dll").write_bytes(b"MZ")
    return root / "game"


def test_roundtrip(tmp_path):
    game = make_game(tmp_path)
    assert engine.detect(game)[0][1].name == "unity_dsm"
    eng = engine.get("unity_dsm")(dict(KEY))
    work, out = tmp_path / "work", tmp_path / "out"
    eng.unpack(game, work)
    es = eng.extract(work)
    assert [(e.source, e.speaker, e.meta["kind"]) for e in es] == [
        ("こんにちは", "アイ", "text"), ("旁白一句", "", "text"), ("選ぶA", "", "choice"),
        ("選ぶB", "", "choice"), ("おわり", "アイ", "text"), ("アイ", "", "name")]
    assert es[0].meta["bg"] == "bgimage/bg01" and es[0].meta["voice"] == "voice/v001" and "voice" not in es[1].meta
    assert es[1].scene == "sel" and es[4].scene == "a"
    assert eng.verify(work) == []
    eng.inject(work, es)
    with pytest.raises(ValueError):
        eng.repack(work, out)  # 沒有譯文
    assert eng.resource(work, "bgimage/bg01").read_bytes()[:4] == b"\x89PNG"

    es[0].target = "你好\n第二行"
    es[2].target = "選A"
    es[1].target = "*會被略過"
    es[5].target = "小愛"
    eng.inject(work, es)
    eng.repack(work, out)
    plain, _ = ud.decrypt((out / "GameMaterial" / "data.dsm").read_bytes(), KEY)
    lines = plain.decode().split("\r\n")
    assert len(lines) == len(SCRIPT.split("\r\n"))
    assert "你好[r]第二行" in lines and "選A" in lines and "旁白一句" in lines
    assert lines.count('[OnName num="小愛"]') == 2
    assert (out / "GameMaterial" / "system" / "name").read_bytes() == NAMES.replace("アイ", "小愛").encode()
    assert [p for p in eng.verify(work)] == ["data#8：譯文不能以「*」開頭（遊戲會當成註解或指令略過）（已保留原文）"]


def test_unknown_key_hints(tmp_path):
    game = make_game(tmp_path, key={"password": "other", "salt": "zzzzzzzz"})
    with pytest.raises(ValueError, match="DecryptString"):
        engine.get("unity_dsm")({}).unpack(game, tmp_path / "work")


def test_plain_data_txt(tmp_path):
    game = make_game(tmp_path, txt=True)
    eng = engine.get("unity_dsm")()
    eng.unpack(game, tmp_path / "work")
    es = eng.extract(tmp_path / "work")
    assert eng.verify(tmp_path / "work") == []
    es[0].target = "你好"
    eng.inject(tmp_path / "work", es)
    eng.repack(tmp_path / "work", tmp_path / "out")
    assert (tmp_path / "out" / "GameMaterial" / "data.txt").read_bytes().startswith(ud.BOM + ";//註解".encode())


def test_detect_needs_unity(tmp_path):
    game = make_game(tmp_path)
    for f in (game / "Game_Data").rglob("*.dll"):
        f.unlink()
    assert ud.UnityDsmEngine.detect(game) == 0.0
