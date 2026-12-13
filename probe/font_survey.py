"""一次性調查：下載候選開源字型，量授權檔、大小、缺字（cp950 / GB2312 / JIS X 0208）、可變字型、GDI 名稱與字重。只在 CI 跑。"""
import ctypes, io, json, os, re, subprocess, sys, urllib.request, zipfile
from ctypes import wintypes
from pathlib import Path
from fontTools.ttLib import TTFont, TTCollection

REPOS = ["lxgw/kose-font", "lxgw/yozai-font", "ButTaiwan/iansui",
         "justfont/open-huninn-font", "chiron-fonts/chiron-goround-tc", "max32002/JasonHandwriting",
         "Buernia/ChillRound", "nowar-fonts/Nowar-Rounded", "adobe-fonts/source-han-serif"]
GFONTS = ["ofl/zcoolkuaile", "ofl/mplusrounded1c", "ofl/zenmarugothic", "ofl/kleeone", "ofl/hachimarupop"]
SKIP = re.compile(r"woff|web|mono|source|\.7z$|super|otc|var", re.I)
W = Path("survey"); W.mkdir(exist_ok=True)
TOK = os.environ["GH_TOKEN"]


def get(url, raw=False):
    r = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOK}"} if "api.github" in url else {})
    with urllib.request.urlopen(r) as f:
        d = f.read()
    return d if raw else json.loads(d)


def sets():
    out = {}
    for name, codec, lo in (("JIS", "euc_jp", 0xA1), ("cp950", "cp950", 0x40), ("GB2312", "gb2312", 0xA1)):
        s = set()
        for a in range(0x81, 0xFF):
            for b in range(lo, 0xFF):
                try:
                    c = bytes((a, b)).decode(codec)
                except UnicodeDecodeError:
                    continue
                if len(c) == 1 and not 0xE000 <= ord(c) <= 0xF8FF:
                    s.add(c)
        out[name] = s
    return out


SETS = sets()
gdi = ctypes.windll.gdi32
gdi.CreateFontW.restype = wintypes.HFONT
gdi.CreateCompatibleDC.restype = wintypes.HDC
gdi.SelectObject.restype = wintypes.HGDIOBJ
gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
DC = wintypes.HDC(gdi.CreateCompatibleDC(None))


def gdi_check(path, family):
    n = gdi.AddFontResourceExW(str(path), 0x10, None)
    f = gdi.CreateFontW(-24, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0, family)
    old = gdi.SelectObject(DC, f)
    buf = ctypes.create_unicode_buffer(64)
    gdi.GetTextFaceW(DC, 64, buf)
    tm = (ctypes.c_long * 8)()
    gdi.GetTextMetricsW(DC, tm)
    gdi.SelectObject(DC, old); gdi.DeleteObject(f)
    return n, buf.value, tm[7]


def report(path, label):
    fonts = TTCollection(str(path)).fonts if path.suffix.lower() == ".ttc" else [TTFont(str(path))]
    for font in fonts[:1]:
        nm = font["name"]
        fam = nm.getDebugName(1)
        sub = nm.getDebugName(2)
        cmap = font.getBestCmap() or {}
        miss = {k: sum(1 for c in s if ord(c) not in cmap) for k, s in SETS.items()}
        var = "fvar" in font
        cff2 = "CFF2" in font
        n, gname, wt = gdi_check(path, fam)
        print(f"| {label} | {path.name} | {path.stat().st_size / 2**20:.1f} MB | {fam} / {sub} | os2={font['OS/2'].usWeightClass} "
              f"| var={var} cff2={cff2} | 缺 cp950={miss['cp950']} GB2312={miss['GB2312']} JIS={miss['JIS']} "
              f"| GDI faces={n} name={gname!r} weight={wt} |", flush=True)
        print("   copyright:", (nm.getDebugName(0) or "")[:160], "| license:", (nm.getDebugName(13) or "")[:120], flush=True)


def scan(d, label):
    for p in sorted(d.rglob("*")):
        if p.suffix.lower() in (".ttf", ".otf", ".ttc") and not SKIP.search(p.name):
            if re.search(r"Regular|Medium|-R\.|Book|\d", p.name) or len(list(d.rglob("*.?t?"))) < 4:
                try:
                    report(p, label)
                except Exception as e:
                    print(f"| {label} | {p.name} | ERROR {e!r} |")
    lic = [p.name for p in d.rglob("*") if re.search(r"OFL|LICEN", p.name, re.I)]
    print(f"   {label} license files in assets: {lic}")


import traceback


def do_repo(repo):
    try:
        info = get(f"https://api.github.com/repos/{repo}")
        print("   repo license:", (info.get("license") or {}).get("spdx_id"))
        rel = get(f"https://api.github.com/repos/{repo}/releases/latest")
        print("   release:", rel["tag_name"], "assets:", [(a["name"], a["size"] >> 20) for a in rel["assets"]])
    except Exception as e:
        print("   ERROR", e); return
    have_font = any(re.search(r"\.(ttf|otf|ttc)$", a["name"], re.I) for a in rel["assets"])
    d = W / repo.replace("/", "_"); d.mkdir(exist_ok=True)
    for a in rel["assets"]:
        nmz = a["name"]
        if SKIP.search(nmz) and not nmz.lower().endswith(".zip") or a["size"] > 400 << 20:
            continue
        if have_font and nmz.lower().endswith(".zip"):
            continue
        if not re.search(r"\.(ttf|otf|ttc|zip)$", nmz, re.I) or re.search(r"woff|web", nmz, re.I):
            continue
        data = get(a["browser_download_url"], raw=True)
        if nmz.lower().endswith(".zip"):
            zipfile.ZipFile(io.BytesIO(data)).extractall(d / nmz[:-4])
        else:
            (d / nmz).write_bytes(data)
    scan(d, repo)


for repo in REPOS:
    print(f"\n## {repo}", flush=True)
    try:
        do_repo(repo)
    except BaseException:
        traceback.print_exc(file=sys.stdout)
    sys.stdout.flush()

for g in GFONTS:
    print(f"\n## google/fonts {g}", flush=True)
    d = W / g.replace("/", "_"); d.mkdir(exist_ok=True)
    try:
        for it in get(f"https://api.github.com/repos/google/fonts/contents/{g}"):
            if it["name"].endswith((".ttf", ".txt")):
                (d / it["name"]).write_bytes(get(it["download_url"], raw=True))
        scan(d, g)
    except BaseException:
        traceback.print_exc(file=sys.stdout)
