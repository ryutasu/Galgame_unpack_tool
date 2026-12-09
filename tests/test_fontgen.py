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
