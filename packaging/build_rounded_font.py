"""免轉區預設圓體：從 Resource Han Rounded 1.910（SIL OFL 1.1）切出固定 Medium 的字型。

上游只發行 CFF2 可變字型，而遊戲用的 GDI 只畫可變字型的預設粗細（ExtraLight），
選 Medium 沒有效果；所以建置時把 wght=500、ROND=100 算進字形，存成一般 CFF 字型。
來源壓縮檔與授權檔固定版本與 sha256，上游換檔時這裡會報錯。

衍生字型依 OFL 改用自己的英數名稱（不用保留名 "Source"），並保留原著作權聲明：
    GalTL Rounded J / GalTL Rounded TC / GalTL Rounded SC

需要 fonttools、cffsubr（重新產生子程式，檔案從約 40MB 降到約 21MB），解 7z 用 py7zr 或系統的 7z。
三個字型平行建置，約 30 分鐘、每個行程約 1.5GB 記憶體。輸出到 galtl/tools/fonts/。

    python packaging/build_rounded_font.py
    python packaging/build_rounded_font.py --key   # 印出快取鍵（CI 用）
"""
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cffsubr

from fontTools.cffLib.CFF2ToCFF import desubroutinizeCharString
from fontTools.misc.fixedTools import otRound
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from fontTools.varLib.varStore import VarStoreInstancer

VERSION = "1.910"
ARCHIVE = ("https://github.com/CyanoHao/Resource-Han-Rounded/releases/download/v1.910/RHR-CFF2-OTC-1.910.7z",
           "4e3dbc3e31bede6c949ba16554459b906ed5eeecb27154d01d809cca70acc4ab")
LICENSE = ("https://raw.githubusercontent.com/CyanoHao/Resource-Han-Rounded/"
           "be90fee7a031c1297da5a260ccfb91756088d51c/OFL-License.txt",
           "586a072c53a12f6e4389f0eb6034f9780afcb9f0a49558e9ed299664ab1107d8")
TTC = "ResourceHanRounded-VF.ttc"
FACES = {"J": 0, "SC": 2, "TC": 3}  # 我們的字尾: TTC 內的序號（J K SC TC HC）
LOCATION = {"wght": 500, "ROND": 100}
FAMILY = "GalTL Rounded"
# 改了會影響輸出字型的程式邏輯（切字、改名、子程式化）時把這個數字加一；只改註解或說明不用動，CI 快取就不會失效
BUILD_REV = 1
DEST = Path(__file__).resolve().parent.parent / "galtl" / "tools" / "fonts"


def fetch(url: str, sha: str) -> bytes:
    data = urllib.request.urlopen(url, timeout=300).read()
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        raise SystemExit(f"{url}: sha256 mismatch {got} (expected {sha})")
    return data


def extract(archive: Path, out: Path) -> Path:
    try:
        import py7zr
        with py7zr.SevenZipFile(archive) as z:
            z.extract(out, targets=[TTC])
    except ImportError:
        exe = shutil.which("7z") or shutil.which("7za") or r"C:\Program Files\7-Zip\7z.exe"
        subprocess.run([exe, "x", "-y", f"-o{out}", str(archive), TTC], check=True, stdout=subprocess.DEVNULL)
    return out / TTC


def _blend_cff2(varfont, axisLimits, *, downgrade=False, **_):
    """取代 instancer.instantiateCFF2：逐字把 blend 算成定值。

    原版會先把全部字形轉成指令清單再一起處理，這套 4.4 萬字的字型要吃十幾 GB 記憶體。
    這裡只處理「全部軸都固定」的情況：關掉子程式後逐字代入，記憶體約 1 GB。
    shortcut: 相對座標逐一四捨五入，誤差最多累積幾個單位（1000 單位 em，24px 下約 0.05px）。
    """
    loc = axisLimits.pinnedLocation()
    cff = varfont["CFF2"].cff
    top = cff.topDictIndex[0]
    store = top.VarStore.otVarStore
    vi = VarStoreInstancer(store, varfont["fvar"].axes, loc)
    nregions = [d.VarRegionCount for d in store.VarData]

    for name in top.CharStrings.keys():
        cs = top.CharStrings[name]
        desubroutinizeCharString(cs)
        vsindex = getattr(cs.private, "vsindex", 0)
        out, stack = [], []
        for tok in cs.program:
            if isinstance(tok, str):
                if tok == "blend":
                    n = stack.pop()
                    k = nregions[vsindex]
                    base = len(stack) - n * (k + 1)
                    vals = [stack[base + i] + vi.interpolateFromDeltas(vsindex, stack[base + n + i * k:base + n + (i + 1) * k])
                            for i in range(n)]
                    del stack[base:]
                    stack += vals
                    continue
                if tok == "vsindex":
                    vsindex = stack.pop()
                    continue
                out += [otRound(v) for v in stack]
                out.append(tok)
                stack = []
            elif isinstance(tok, bytes):  # hintmask/cntrmask 的遮罩
                out.append(tok)
            else:
                stack.append(tok)
        out += [otRound(v) for v in stack]
        cs.program = out

    for fd in top.FDArray:
        p = fd.Private
        vsindex = getattr(p, "vsindex", 0)
        for key, val in list(p.rawDict.items()):
            if isinstance(val, list) and any(isinstance(v, list) for v in val):
                val = [otRound(v[0] + vi.interpolateFromDeltas(vsindex, v[1:])) if isinstance(v, list) else v for v in val]
                p.rawDict[key] = val
                setattr(p, key, val)
        for key in ("vsindex", "blend"):
            p.rawDict.pop(key, None)
            if hasattr(p, key):
                delattr(p, key)
    cff.GlobalSubrs.items[:] = []
    for fd in top.FDArray:
        if hasattr(fd.Private, "Subrs"):
            del fd.Private.Subrs
            fd.Private.rawDict.pop("Subrs", None)
    del top.VarStore
    top.rawDict.pop("VarStore", None)
    return downgrade


def build_face(ttc: Path, index: int, suffix: str) -> bytes:
    font = TTFont(ttc, fontNumber=index)
    sort_pairs(font)
    orig = instancer.instantiateCFF2
    instancer.instantiateCFF2 = _blend_cff2
    try:
        font = instancer.instantiateVariableFont(font, LOCATION, downgradeCFF2=True)
    finally:
        instancer.instantiateCFF2 = orig
    rename(font, suffix)
    missing = coverage_missing(font)
    if missing:
        raise SystemExit(f"{suffix}: missing {len(missing)} chars, e.g. {missing[:10]}")
    cffsubr.subroutinize(font)
    font["head"].created = font["head"].modified = 3733516800  # 固定為上游發行日 2022-04-23：可重現建置
    font.recalcTimestamp = False
    buf = io.BytesIO()
    font.save(buf)
    return buf.getvalue()


# 上游原本就沒有的字（不是切字造成的）：cp950 的 A1C5 對應 U+02CD（ˍ），Windows 會用字型連結補上
KNOWN_MISSING = {"\u02cd"}


def charset() -> set[str]:
    """日文 JIS X 0208（euc_jp）、繁中 Big5（Windows cp950）、簡中 GB2312 的全部雙位元組字元（不含造字區）。"""
    need = set()
    for codec, lo in (("euc_jp", 0xA1), ("cp950", 0x40), ("gb2312", 0xA1)):
        for a in range(0x81, 0xFF):
            for b in range(lo, 0xFF):
                try:
                    c = bytes((a, b)).decode(codec)
                except UnicodeDecodeError:
                    continue
                if len(c) == 1 and not 0xE000 <= ord(c) <= 0xF8FF:
                    need.add(c)
    return need


def coverage_missing(font: TTFont) -> list[str]:
    cmap = font.getBestCmap()
    return sorted(c for c in charset() - KNOWN_MISSING if ord(c) not in cmap)


def sort_pairs(font: TTFont) -> None:
    """上游 GPOS 的 PairPos 第二字沒照字形序號排（規格要求要排），instancer 合併時會報錯。"""
    for lk in font["GPOS"].table.LookupList.Lookup:
        for st in lk.SubTable:
            st = getattr(st, "ExtSubTable", st)
            if getattr(st, "LookupType", 0) == 2 and st.Format == 1:
                for ps in st.PairSet:
                    ps.PairValueRecord.sort(key=lambda r: font.getGlyphID(r.SecondGlyph))


def rename(font: TTFont, suffix: str) -> None:
    family = f"{FAMILY} {suffix}"
    ps = f"GalTLRounded{suffix}-Medium"
    name = font["name"]
    copyright_ = name.getDebugName(0)
    keep = {0, 13, 14}
    name.names = [r for r in name.names if r.nameID in keep]
    for nid, text in {
        0: copyright_,
        1: family, 2: "Regular", 3: f"GalTL: {family} {VERSION}", 4: family,
        5: f"Version {VERSION}", 6: ps,
        10: f"Static Medium (wght 500) instance of Resource Han Rounded {VERSION} by Cyano Hao, "
            "renamed for the GalTL project. Licensed under the SIL Open Font License 1.1.",
    }.items():
        name.setName(text, nid, 3, 1, 0x409)
        name.setName(text, nid, 1, 0, 0)
    cff = font["CFF "].cff
    cff.fontNames = [ps]
    top = cff.topDictIndex[0]
    for i, fd in enumerate(getattr(top, "FDArray", [])):
        if hasattr(fd, "FontName"):
            fd.FontName = f"{ps}-{i}"
    for key in ("FullName", "FamilyName", "Weight"):
        if hasattr(top, key):
            setattr(top, key, {"FullName": family, "FamilyName": family, "Weight": "Medium"}[key])
    for tag in ("STAT",):
        if tag in font:
            del font[tag]


def cache_key() -> str:
    """只取會影響輸出的東西：來源與授權檔雜湊、字型序號、座標、名稱、版本、BUILD_REV。"""
    parts = (BUILD_REV, VERSION, ARCHIVE[1], LICENSE[1], sorted(FACES.items()), sorted(LOCATION.items()), FAMILY)
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def main() -> int:
    if "--key" in sys.argv:
        print(cache_key())
        return 0
    DEST.mkdir(exist_ok=True)
    (DEST / "OFL-ResourceHanRounded.txt").write_bytes(fetch(*LICENSE))
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        archive = tmp / "rhr.7z"
        archive.write_bytes(fetch(*ARCHIVE))
        ttc = extract(archive, tmp / "x")
        with ProcessPoolExecutor(len(FACES)) as pool:
            jobs = {s: pool.submit(build_face, ttc, i, s) for s, i in FACES.items()}
            for suffix, job in jobs.items():
                dst = DEST / f"GalTLRounded-{suffix}.otf"
                data = job.result()
                dst.write_bytes(data)
                print(f"{dst.name}: {len(data):,} bytes")  # 只印 ASCII：Windows 主控台是 cp1252
    return 0


if __name__ == "__main__":
    sys.exit(main())
