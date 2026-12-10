"""Resource Han Rounded 評估：列出 release、下載、雜湊、字型資訊、涵蓋範圍、GDI 能否畫出。"""
import ctypes, ctypes.wintypes as W, hashlib, json, os, subprocess, urllib.request
from pathlib import Path
from fontTools.ttLib import TTCollection, TTFont

def get(url):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "User-Agent": "probe"})
    return urllib.request.urlopen(req, timeout=300).read()

rels = json.loads(get("https://api.github.com/repos/CyanoHao/Resource-Han-Rounded/releases?per_page=10"))
for r in rels:
    print("REL", r["tag_name"], r["published_at"], "prerelease" if r["prerelease"] else "")
    for a in r["assets"]:
        print("   ", a["name"], a["size"])
out = Path("rhr"); out.mkdir()
rel = rels[0]
picked = [a for a in rel["assets"] if "OTC" in a["name"].upper()] or rel["assets"][:1]
for a in picked:
    data = urllib.request.urlopen(urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "probe"}), timeout=600).read()
    print("ASSET", a["name"], len(data), hashlib.sha256(data).hexdigest(), a["browser_download_url"])
    (out / a["name"]).write_bytes(data)
    subprocess.run(["7z", "x", "-y", f"-o{out}", str(out / a["name"])], check=True, capture_output=True)
lic = [p for p in out.rglob("*") if p.is_file() and "lic" in p.name.lower()]
print("LICENSE FILES", [str(p) for p in lic])
for p in lic:
    t = p.read_text(errors="replace")
    print("  ", p.name, "SIL OPEN FONT LICENSE" in t.upper(), hashlib.sha256(p.read_bytes()).hexdigest())

def charset(enc, ranges):
    s = set()
    for hi in ranges[0]:
        for lo in ranges[1]:
            try:
                c = bytes([hi, lo]).decode(enc)
                if len(c) == 1: s.add(c)
            except UnicodeDecodeError:
                pass
    return s
SJIS = charset("cp932", (range(0x81, 0xF0), range(0x40, 0xFD)))
BIG5 = charset("big5", (range(0xA4, 0xFA), range(0x40, 0xFF)))
GB = charset("gb2312", (range(0xB0, 0xF8), range(0xA1, 0xFF)))
print("charset sizes", len(SJIS), len(BIG5), len(GB))

fonts = sorted(p for p in out.rglob("*") if p.suffix.lower() in (".otc", ".ttc", ".otf", ".ttf"))
for p in fonts:
    print("FONTFILE", p.name, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    faces = TTCollection(str(p)).fonts if p.suffix.lower() in (".otc", ".ttc") else [TTFont(str(p))]
    for i, f in enumerate(faces):
        name = f["name"]
        fam = name.getDebugName(1); full = name.getDebugName(4); typo = name.getDebugName(16)
        cmap = set(chr(c) for c in f.getBestCmap())
        outl = "CFF2" if "CFF2" in f else "CFF" if "CFF " in f else "glyf" if "glyf" in f else "?"
        inst = []
        if "fvar" in f:
            inst = [(name.getDebugName(x.subfamilyNameID), x.coordinates) for x in f["fvar"].instances]
            axes = [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in f["fvar"].axes]
        else:
            axes = []
        print(f"  [{i}] fam={fam!r} typo={typo!r} full={full!r} outline={outl} glyphs={len(cmap)} "
              f"missing SJIS={len(SJIS - cmap)} BIG5={len(BIG5 - cmap)} GB2312={len(GB - cmap)}")
        print("      axes", axes)
        print("      instances", inst[:20])

# GDI：私有載入，逐個家族名稱試畫
gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
gdi.AddFontResourceExW.argtypes = [W.LPCWSTR, W.DWORD, ctypes.c_void_p]
for p in fonts:
    print("AddFontResourceEx", p.name, gdi.AddFontResourceExW(str(p.resolve()), 0x10, None))
names = set()
EnumProc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, W.DWORD, W.LPARAM)
class LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", W.LONG), ("lfWidth", W.LONG), ("lfEscapement", W.LONG), ("lfOrientation", W.LONG),
                ("lfWeight", W.LONG), ("lfItalic", W.BYTE), ("lfUnderline", W.BYTE), ("lfStrikeOut", W.BYTE),
                ("lfCharSet", W.BYTE), ("lfOutPrecision", W.BYTE), ("lfClipPrecision", W.BYTE),
                ("lfQuality", W.BYTE), ("lfPitchAndFamily", W.BYTE), ("lfFaceName", W.WCHAR * 32)]
def cb(lf, tm, t, lp):
    names.add(ctypes.cast(lf, ctypes.POINTER(LOGFONTW)).contents.lfFaceName)
    return 1
proc = EnumProc(cb)
dc = gdi.CreateCompatibleDC(None)
lf = LOGFONTW(); lf.lfCharSet = 1
gdi.EnumFontFamiliesExW(dc, ctypes.byref(lf), proc, 0, 0)
rhr = sorted(n for n in names if "Resource" in n or "RHR" in n or "Rounded" in n)
print("GDI FAMILIES", rhr)

class BMI(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD), ("pad", W.DWORD * 4)]
def render(face, weight, text):
    bmi = BMI(); bmi.biSize = 40; bmi.biWidth = 256; bmi.biHeight = -64; bmi.biPlanes = 1; bmi.biBitCount = 32
    bits = ctypes.c_void_p()
    bmp = gdi.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    gdi.SelectObject(dc, bmp)
    gdi.PatBlt(dc, 0, 0, 256, 64, 0x00FF0062)
    f = gdi.CreateFontW(48, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, face)
    gdi.SelectObject(dc, f)
    buf = ctypes.create_unicode_buffer(64); gdi.GetTextFaceW(dc, 64, buf)
    gdi.TextOutW(dc, 2, 2, text, len(text)); gdi.GdiFlush()
    raw = ctypes.string_at(bits, 256 * 64 * 4)
    dark = sum(1 for i in range(0, len(raw), 4) if raw[i] < 128)
    return buf.value, dark, hashlib.md5(raw).hexdigest()[:8]
TEXT = "あ漢字们個學"  # あ漢字们個學
print("baseline Arial", render("Arial", 400, TEXT))
for n in rhr:
    for w in (400, 500, 700):
        print("RENDER", n, w, render(n, w, TEXT))
