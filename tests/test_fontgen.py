"""借字字型產生器：用程式產生的極小字型測試，不放任何真實字型檔。"""
import json

import pytest

pytest.importorskip("fontTools")
from fontTools.ttLib import TTFont  # noqa: E402

from galtl.tools import fontgen  # noqa: E402


def test_build_font_remaps_borrowed_codepoints(tmp_path):
    src, out = tmp_path / "zh.ttf", tmp_path / "out.ttf"
    fontgen.tiny_font({"这": 900, "们": 800, "纊": 300, "あ": 500}, src, family="ZhSans")
    cmap = {"这": "纊", "们": "褜", "缺": "鍈"}  # 「缺」來源字型沒有
    missing = fontgen.build_font(src, cmap, out, family="GalTL Gothic")
    assert missing == ["缺"]

    f = TTFont(str(out))
    best = f.getBestCmap()
    assert best[ord("纊")] == best[ord("这")] == "g8FD9"  # 借用碼位畫原字
    assert best[ord("褜")] == "g4EEC"                     # 原本沒有的碼位也補上
    assert ord("鍈") not in best                          # 缺字形的維持原狀
    assert best[ord("あ")] == "g3042"                     # 其餘字形保留
    assert f["hmtx"]["g8FD9"][0] == 900
    assert f["name"].getDebugName(1) == "GalTL Gothic"
    assert f["name"].getDebugName(6) == "GalTLGothic-Regular"
    assert f["OS/2"].ulCodePageRange1 & (1 << fontgen.JIS_CODEPAGE_BIT)


def test_cli(tmp_path, capsys):
    src, out, cm = tmp_path / "zh.ttf", tmp_path / "out.ttf", tmp_path / "galtl_charmap.json"
    fontgen.tiny_font({"这": 900, "纊": 300}, src)
    cm.write_text(json.dumps({"这": "纊"}, ensure_ascii=False), encoding="utf-8")
    assert fontgen.main([str(src), str(cm), "-o", str(out), "--family", "X"]) == 0
    assert TTFont(str(out)).getBestCmap()[ord("纊")] == "g8FD9"
    assert fontgen.self_check(tmp_path)


def test_rejects_bad_charmap(tmp_path):
    src = tmp_path / "zh.ttf"
    fontgen.tiny_font({"这": 900}, src)
    with pytest.raises(ValueError):
        fontgen.build_font(src, {"这们": "纊"}, tmp_path / "o.ttf")


def test_bundled_font_and_license_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(fontgen, "BASE_DIR", tmp_path)
    assert fontgen.bundled_font("zh-Hant") is None  # 沒內附（從原始碼執行）
    fontgen.tiny_font({"这": 900}, tmp_path / fontgen.BASE_FONT)
    assert fontgen.bundled_font("zh-Hant") == (tmp_path / fontgen.BASE_FONT, 3)
    assert fontgen.bundled_font("zh-Hans")[1] == 2

    src = tmp_path / "a.ttf"
    fontgen.tiny_font({"这": 900}, src)
    assert "沒有標示開放授權" in fontgen.license_warning(src)
    f = TTFont(str(src))
    f["name"].setName("Microsoft Corporation", 8, 3, 1, 0x409)
    f.save(str(src))
    assert "Windows 系統字型" in fontgen.license_warning(src)
    f["name"].setName("This Font Software is licensed under the SIL Open Font License, Version 1.1.", 13, 3, 1, 0x409)
    f.save(str(src))
    assert fontgen.license_warning(src) is None
