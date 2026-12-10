"""在 Windows 上用 GDI 檢查建好的圓體（packaging/build_rounded_font.py 的輸出）：

    python font_check.py <字型資料夾>

每個 GalTLRounded-*.otf：私有載入後 GDI 認得家族名、字重是 500、
JIS X 0208 / Big5 / GB2312 全部有字（GetGlyphIndicesW 不回 0xFFFF），
而且 GDI 實際畫出的筆畫比 Noto Sans CJK Regular（400）粗：
可變字型版在 GDI 只會畫 ExtraLight（200），用墨量比較就分得出來。
"""
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packaging"))
from build_rounded_font import FAMILY, FACES  # noqa: E402

gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
FR_PRIVATE, GGI_MARK_NONEXISTING_GLYPHS = 0x10, 1
gdi.CreateFontW.restype = wintypes.HFONT
gdi.CreateCompatibleDC.restype = wintypes.HDC
gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi.SelectObject.restype = wintypes.HGDIOBJ
gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]


class TEXTMETRICW(ctypes.Structure):
    _fields_ = [(n, ctypes.c_long) for n in ("tmHeight", "tmAscent", "tmDescent", "tmInternalLeading",
                                             "tmExternalLeading", "tmAveCharWidth", "tmMaxCharWidth",
                                             "tmWeight", "tmOverhang", "tmDigitizedAspectX", "tmDigitizedAspectY")] + \
               [(n, ctypes.c_wchar) for n in ("tmFirstChar", "tmLastChar", "tmDefaultChar", "tmBreakChar")] + \
               [(n, ctypes.c_byte) for n in ("tmItalic", "tmUnderlined", "tmStruckOut", "tmPitchAndFamily", "tmCharSet")]


def charset_text() -> str:
    need = set()
    for codec, lo in (("euc_jp", 0xA1), ("big5", 0x40), ("gb2312", 0xA1)):
        for a in range(0x81, 0xFF):
            for b in range(lo, 0xFF):
                try:
                    c = bytes((a, b)).decode(codec)
                except UnicodeDecodeError:
                    continue
                if len(c) == 1 and not 0xE000 <= ord(c) <= 0xF8FF:
                    need.add(c)
    return "".join(sorted(need))


def ink(dc, face: str) -> int:
    """在 400x80 的單色點陣畫一段字，回傳黑點數。"""
    font = gdi.CreateFontW(-48, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, face)  # NONANTIALIASED
    bmp = gdi.CreateCompatibleBitmap(dc, 400, 80)
    old_b, old_f = gdi.SelectObject(dc, bmp), gdi.SelectObject(dc, font)
    gdi.PatBlt(dc, 0, 0, 400, 80, 0x00FF0062)  # WHITENESS
    text = "永和國語漢字"
    gdi.TextOutW(dc, 0, 0, text, len(text))
    n = sum(1 for y in range(80) for x in range(400) if gdi.GetPixel(dc, x, y) == 0)
    gdi.SelectObject(dc, old_b), gdi.SelectObject(dc, old_f)
    gdi.DeleteObject(bmp), gdi.DeleteObject(font)
    return n


def main(argv) -> int:
    fonts = Path(argv[1])
    text = charset_text()
    dc = gdi.CreateCompatibleDC(None)
    noto = fonts / "NotoSansCJK-Regular.ttc"
    gdi.AddFontResourceExW(str(noto), FR_PRIVATE, None)
    ref = ink(dc, "Noto Sans CJK TC")
    print(f"Noto Sans CJK TC Regular ink: {ref}")
    fail = 0
    for suffix in FACES:
        path = fonts / f"GalTLRounded-{suffix}.otf"
        face = f"{FAMILY} {suffix}"
        added = gdi.AddFontResourceExW(str(path), FR_PRIVATE, None)
        font = gdi.CreateFontW(-24, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0, face)
        old = gdi.SelectObject(dc, font)
        name = ctypes.create_unicode_buffer(64)
        gdi.GetTextFaceW(dc, 64, name)
        tm = TEXTMETRICW()
        gdi.GetTextMetricsW(dc, ctypes.byref(tm))
        idx = (wintypes.WORD * len(text))()
        gdi.GetGlyphIndicesW(dc, text, len(text), idx, GGI_MARK_NONEXISTING_GLYPHS)
        missing = sum(1 for i in idx if i == 0xFFFF)
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(font)
        n = ink(dc, face)
        ok = added == 1 and name.value == face and tm.tmWeight == 500 and missing == 0 and n > ref * 1.05
        fail += not ok
        print(f"{face}: faces={added} gdi_name={name.value!r} weight={tm.tmWeight} "
              f"chars={len(text)} missing={missing} ink={n} ({n / ref:.2f}x Noto) {'OK' if ok else 'FAIL'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
