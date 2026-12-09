"""借字字型產生器：讓「借字表」在遊戲裡顯示成真正的中文字。

背景：BGI、QLIE 等引擎只能畫 CP932 的字，譯文裡 CP932 沒有的字會換成「借用字」寫進腳本
（galtl_charmap.json，格式 {原字: 借用字}，與 BGI / QLIE 引擎輸出的一致）。
遊戲畫借用字時，Windows 會到字型裡找借用字 Unicode 碼位的字形，
所以只要做一個字型：在每個借用字的碼位放上原字的字形，遊戲就會顯示正確的中文。

做法：以使用者提供的中文字型（TTF / OTF / TTC）為底，只改 cmap（借用字碼位 → 原字的字形），
字形資料本身不動；改字型家族名（遊戲設定要指定的名字）；並宣告支援日文字碼頁，
避免遊戲以 SHIFTJIS_CHARSET 建字型時被 Windows 換成別的字型。

需要 fontTools（pip install "galtl[font]"）。

用法：
    python -m galtl.tools.fontgen 中文字型.ttf galtl_charmap.json -o out.ttf --family "GalTL Gothic"
    （TTC 用 --index 選第幾個字型；OTF 輸出仍是 CFF 外框，副檔名請用 .otf）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

JIS_CODEPAGE_BIT = 17  # OS/2 ulCodePageRange1：932 JIS/Japan

# 內建底字型：Noto Sans CJK（= 思源黑體，SIL OFL 1.1，可修改、可再散佈，改過的版本須換名字）。
# 字型檔不進倉庫，由 packaging/fetch_font.py 下載（固定版本與雜湊），Windows 版內附。
# 用完整 CJK 版而不是只含繁或簡的子集：子集缺兩千多個日文漢字，遊戲裡沒翻的日文會變方塊。
BASE_DIR = Path(__file__).with_name("fonts")
BASE_FONT = "NotoSansCJK-Regular.ttc"
BASE_LICENSE = "OFL.txt"
BASE_INDEX = {"zh-Hant": 3, "zh-Hans": 2}  # TTC 內第幾個字型：3 = Noto Sans CJK TC，2 = SC
OPEN_LICENSES = ("Open Font License", "Apache License")


def bundled_font(lang: str = "zh-Hant") -> tuple[Path, int] | None:
    """內建底字型 (路徑, TTC 索引)，依譯文語言選繁 / 簡字形；沒有內附（例如從原始碼執行）回 None。"""
    path = BASE_DIR / BASE_FONT
    return (path, BASE_INDEX.get(lang, BASE_INDEX["zh-Hant"])) if path.is_file() else None


def license_warning(src: Path | str, index: int = 0) -> str | None:
    """字型不是開放授權時回傳提醒；看字型自己的授權說明（nameID 13）與來源位置。"""
    _require()
    from fontTools.ttLib import TTFont

    name = TTFont(str(src), fontNumber=index, lazy=True)["name"]
    text = lambda i: " ".join(r.toUnicode() for r in name.names if r.nameID == i)  # noqa: E731
    if any(k in text(13) for k in OPEN_LICENSES):
        return None
    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if "Microsoft" in text(0) + text(7) + text(8) or Path(src).resolve().parent == fonts_dir.resolve():
        return ("這是 Windows 系統字型（例如微軟正黑體、微軟雅黑），授權不允許修改後再散佈："
                "做成的借字字型只能自己測試，不能放進交付給官方或玩家的成品。")
    return "這個字型沒有標示開放授權（例如 SIL OFL），請先確認授權允許修改與再散佈，再放進交付的成品。"


def _require():
    try:
        from fontTools import ttLib  # noqa: F401
    except ImportError as e:
        raise RuntimeError('需要 fontTools：pip install "galtl[font]"（或 pip install fonttools）') from e


def build_font(src: Path | str, charmap: dict[str, str], out: Path | str, family: str | None = None,
               index: int = 0) -> list[str]:
    """產生借字字型。回傳來源字型缺字形的原字（這些借用碼位維持原狀，遊戲會顯示成借用字）。"""
    _require()
    from fontTools.ttLib import TTFont

    font = TTFont(str(src), fontNumber=index, lazy=False)
    best = font.getBestCmap()
    missing, remap = [], {}
    for real, borrowed in charmap.items():
        if len(real) != 1 or len(borrowed) != 1:
            raise ValueError(f"借字表每項必須是單一字元：{real!r} -> {borrowed!r}")
        glyph = best.get(ord(real))
        if glyph is None:
            missing.append(real)
        else:
            remap[ord(borrowed)] = glyph
    for table in font["cmap"].tables:
        if table.isUnicode():
            if table.format in (0, 2, 6, 8, 10, 13, 14):  # 只改通用的 4 / 12 子表
                continue
            table.cmap.update(remap)
    os2 = font["OS/2"]
    if os2.version >= 1:
        os2.ulCodePageRange1 |= 1 << JIS_CODEPAGE_BIT
    if family:
        rename(font, family)
    font.save(str(out))
    return missing


def rename(font, family: str) -> None:
    """改家族名（nameID 1/4/16 全部語系，6 為 PostScript 名，只能 ASCII）。"""
    ps = "".join(c for c in family if c.isascii() and c.isalnum()) or "GalTLFont"
    name = font["name"]
    style = name.getDebugName(2) or "Regular"
    for rec in list(name.names):
        # Mac 平台（platformID 1）的名稱是單位元組編碼，中文名寫不進去：那些紀錄改用 ASCII 名
        fam = family if rec.platformID in (0, 3) else ps
        if rec.nameID in (1, 16):
            name.setName(fam, rec.nameID, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 4:
            full = fam if style == "Regular" else f"{fam} {style}"
            name.setName(full, 4, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 6:
            name.setName(f"{ps}-{style.replace(' ', '')}", 6, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 3:
            name.setName(f"galtl:{ps}", 3, rec.platformID, rec.platEncID, rec.langID)
    # Windows 依 nameID 1（3,1,0x409 等）比對字型名；保證至少有英文語系的紀錄
    name.setName(family, 1, 3, 1, 0x409)
    name.setName(family if style == "Regular" else f"{family} {style}", 4, 3, 1, 0x409)
    name.setName(f"{ps}-{style.replace(' ', '')}", 6, 3, 1, 0x409)
    if "CFF " in font:
        font["CFF "].cff.fontNames = [f"{ps}-{style.replace(' ', '')}"]


def tiny_font(chars: dict[str, int], path: Path | str, family: str = "Tiny") -> None:
    """測試用：每個字一個方塊字形，寬度不同以便辨認（chars = {字: 寬度}）。"""
    _require()
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    names = [".notdef"] + [f"g{ord(c):04X}" for c in chars]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({ord(c): f"g{ord(c):04X}" for c in chars})
    glyphs, metrics = {}, {}
    for n, w in [(".notdef", 500)] + [(f"g{ord(c):04X}", w) for c, w in chars.items()]:
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0)); pen.lineTo((0, 700)); pen.lineTo((w, 700)); pen.lineTo((w, 0)); pen.closePath()
        glyphs[n], metrics[n] = pen.glyph(), (w, 0)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=880, descent=-120)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2(version=4)
    fb.setupPost()
    fb.save(str(path))


def self_check(tmp: Path) -> bool:
    """打包版冒煙測試：建極小字型 → 借字 → 讀回確認。"""
    from fontTools.ttLib import TTFont
    src, out = Path(tmp) / "a.ttf", Path(tmp) / "b.ttf"
    tiny_font({"这": 900, "纊": 300}, src)
    build_font(src, {"这": "纊"}, out, family="GalTL Check")
    f = TTFont(str(out))
    return f.getBestCmap()[ord("纊")] == "g8FD9" and f["name"].getDebugName(1) == "GalTL Check"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="產生借字字型（借用字碼位放上原字字形）")
    ap.add_argument("font", help="中文字型 TTF / OTF / TTC")
    ap.add_argument("charmap", help="galtl_charmap.json（{原字: 借用字}）")
    ap.add_argument("-o", "--out", required=True, help="輸出字型（TrueType 來源用 .ttf，CFF 來源用 .otf）")
    ap.add_argument("--family", help="新的字型家族名（遊戲設定要填的名字；建議 ASCII）")
    ap.add_argument("--index", type=int, default=0, help="TTC 內第幾個字型（從 0 起）")
    a = ap.parse_args(argv)
    charmap = json.loads(Path(a.charmap).read_text(encoding="utf-8"))
    missing = build_font(a.font, charmap, a.out, a.family, a.index)
    print(f"已輸出 {a.out}：借字 {len(charmap) - len(missing)} 個")
    if missing:
        print(f"來源字型沒有這些字，遊戲會顯示成借用字：{''.join(missing)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
