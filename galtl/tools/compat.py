"""免轉區輸出：把相容元件（compat/）放進「輸出完整遊戲」的成品。

成品配置（多語言：一次放繁體與簡體）：
    原版檔案（不覆蓋，雙擊原版 exe 就是日文）、<代理名>.dll、galtl_locale.ini、<exe>_CHT/_CHS.exe 啟動檔、
    fonts/（內建圓體 GalTL Rounded，見 packaging/build_rounded_font.py）、lang/<語言>/（該語言的成品與字型）
既有的 ini 會合併，不覆蓋其他語言。
單一語言版：ini 的 lang 寫死、不放啟動檔，雙擊原版 exe 就是該語言。

元件二進位只在 Windows 版內附：建置時由 compat\\build.bat 產生，包成 compat_bin.zip
（PyInstaller 會分析資料夾裡的 DLL 相依並把轉送字串當路徑而失敗，所以用 zip 包起來），用到時解到暫存資料夾。
從原始碼執行時也可以直接放在 compat_bin/。
"""
from __future__ import annotations

import configparser
import hashlib
import re
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

from . import fontgen

BIN_DIR = Path(__file__).with_name("compat_bin")
BIN_ZIP = Path(__file__).with_name("compat_bin.zip")
LAUNCHER = "galtl_launcher.exe"
INI = "galtl_locale.ini"
SUFFIX = {"ja": "JP", "zh-Hant": "CHT", "zh-Hans": "CHS"}
NOTO = {"ja": "Noto Sans CJK JP", "zh-Hant": "Noto Sans CJK TC", "zh-Hans": "Noto Sans CJK SC"}
ROUNDED = {"ja": "J", "zh-Hant": "TC", "zh-Hans": "SC"}  # 預設圓體 GalTL Rounded <字尾>
ROUNDED_LICENSE = "OFL-ResourceHanRounded.txt"
FONT_EXT = {".ttf", ".otf", ".ttc"}
# 輸出時可選的內建字型（packaging/fetch_font.py 下載，SIL OFL）：顯示名, {語言: (字型檔, GDI 家族名, 授權檔)}
_XL, _YZ = ("Xiaolai-Regular.ttf", "Xiaolai", "OFL-Xiaolai.txt"), ("Yozai-Medium.ttf", "Yozai Medium", "OFL-Yozai.txt")
FONT_CHOICES = [
    ("小賴字體（可愛手寫）", {"zh-Hant": _XL, "zh-Hans": _XL}),
    ("悠哉字體（可愛手寫）", {"zh-Hant": _YZ, "zh-Hans": _YZ}),
    ("霞鶩文楷（手寫楷書）", {"zh-Hant": ("LXGWWenKaiTC-Medium.ttf", "LXGW WenKai TC Medium", "OFL-LXGWWenKaiTC.txt"),
                         "zh-Hans": ("LXGWWenKai-Medium.ttf", "LXGW WenKai Medium", "OFL-LXGWWenKai.txt")}),
]
_NOT_GAME = re.compile(r"uninst|bhvc|setup|config|launcher|_(JP|CHT|CHS)$", re.I)


def bin_dir() -> Path:
    """元件二進位所在資料夾：compat_bin/，或把 compat_bin.zip 解到暫存資料夾（依內容雜湊，解一次）。"""
    if BIN_DIR.is_dir() or not BIN_ZIP.is_file():
        return BIN_DIR
    data = BIN_ZIP.read_bytes()
    out = Path(tempfile.gettempdir()) / f"galtl_compat_{hashlib.sha256(data).hexdigest()[:12]}"
    if not (out / LAUNCHER).is_file():
        with zipfile.ZipFile(BIN_ZIP) as z:
            z.extractall(out)
    return out


def available(engine_cls) -> bool:
    """這個引擎支援免轉區，而且元件二進位有內附（Windows 版）。"""
    proxy = getattr(engine_cls, "compat_proxy", "")
    return bool(proxy) and (bin_dir() / proxy).is_file() and (bin_dir() / LAUNCHER).is_file()


def main_exe(game: Path) -> Path | None:
    """遊戲主程式：根目錄最大的 .exe，排除解除安裝、設定工具與我們的啟動檔。"""
    exes = [p for p in Path(game).glob("*.exe") if not _NOT_GAME.search(p.stem)]
    return max(exes, key=lambda p: p.stat().st_size, default=None)


def _langs(langs) -> list[str]:
    return [langs] if isinstance(langs, str) else list(langs)


def files(game: Path, engine_cls, langs, mode: str, font_dirs: dict[str, Path | None],
          font_files: dict[str, list[Path]] | None = None) -> dict[str, Path]:
    """要放進成品的元件檔案 {相對路徑: 來源}（不含 ini 與各語言的成品）。font_dirs = {語言: 專案的 font/}；
    font_files = {語言: 輸出時選的字型與授權檔}，放進 lang/<語言>/fonts/ 給該語言私有載入。"""
    langs = _langs(langs)
    exe = main_exe(game)
    if exe is None:
        raise ValueError(f"在 {game} 找不到遊戲主程式（.exe）")
    bins = bin_dir()
    out = {engine_cls.compat_proxy: bins / engine_cls.compat_proxy}
    if mode == "multi":
        for code in langs:
            out[f"{exe.stem}_{SUFFIX.get(code, code)}.exe"] = bins / LAUNCHER
    base = fontgen.BASE_DIR
    for code in ["ja", *langs] if mode == "multi" else langs:  # 預設字型私有載入，玩家不必安裝
        f = _rounded(code)
        if f:
            out[f"fonts/{f.name}"] = f
            out[f"fonts/{ROUNDED_LICENSE}"] = base / ROUNDED_LICENSE
        elif (base / fontgen.BASE_FONT).is_file():  # 從原始碼執行、沒建圓體時退回 Noto
            out[f"fonts/{fontgen.BASE_FONT}"] = base / fontgen.BASE_FONT
            out[f"fonts/{fontgen.BASE_LICENSE}"] = base / fontgen.BASE_LICENSE
    for lang, font_dir in font_dirs.items():  # 專案 font/ 的字型（借字字型或自備字型）只給該語言私有載入
        for f in sorted(font_dir.rglob("*")) if font_dir and font_dir.is_dir() else []:
            if f.is_file() and (f.suffix.lower() in FONT_EXT or f.name.upper().startswith("OFL")):
                out[f"lang/{lang}/fonts/{f.name}"] = f
    for lang, extra in (font_files or {}).items():
        for f in extra:
            out[f"lang/{lang}/fonts/{f.name}"] = f
    return out


def font_choices(lang: str) -> list[tuple[str, str, Path | None, list[Path]]]:
    """輸出對話框的字型清單：(顯示名, GDI 家族名, 字型檔, 要放進成品的檔案)。第一項是預設圓體；字型檔不在就不列。"""
    base = fontgen.BASE_DIR
    rounded = _rounded(lang)
    out = [("GalTL 圓體（預設）" if rounded else "Noto Sans CJK（預設）", default_font(lang),
            rounded or (base / fontgen.BASE_FONT if (base / fontgen.BASE_FONT).is_file() else None), [])]
    for label, per_lang in FONT_CHOICES:
        if lang in per_lang:
            name, family, lic = per_lang[lang]
            if (base / name).is_file():
                out.append((label, family, base / name, [base / name, base / lic]))
    return out


def font_family(path: Path) -> str:
    """自備字型檔的家族名（GDI 用 name ID 1）；TTC 取第一個字型。"""
    from fontTools.ttLib import TTFont
    with TTFont(path, fontNumber=0, lazy=True) as f:
        name = f["name"].getDebugName(1)
    if not name:
        raise ValueError(f"讀不到 {Path(path).name} 的字型名稱")
    return name


def missing_chars(font: Path, texts) -> dict[str, int]:
    """texts 裡字型沒有的字：{字: 用到它的句數}。空白與控制字元不算。"""
    from fontTools.ttLib import TTFont
    with TTFont(font, fontNumber=0, lazy=True) as f:
        cmap = f.getBestCmap() or {}
    out: dict[str, int] = {}
    for t in texts:
        for c in set(t):
            if ord(c) not in cmap and c.isprintable() and not c.isspace():
                out[c] = out.get(c, 0) + 1
    return out


RT_ICON, RT_GROUP_ICON = 3, 14


def read_icon(exe: Path) -> tuple[bytes, dict[int, bytes]] | None:
    """exe 的主圖示（第一組 RT_GROUP_ICON）：(群組資料, {圖示 ID: 圖示資料})。不是 Windows 或讀不到時回傳 None。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.LoadLibraryExW.restype = wintypes.HMODULE
    k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k.FindResourceW.restype = wintypes.HANDLE
    k.FindResourceW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
    k.LoadResource.restype = wintypes.HANDLE
    k.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    k.LockResource.restype = ctypes.c_void_p
    k.LockResource.argtypes = [wintypes.HANDLE]
    k.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HANDLE]
    k.FreeLibrary.argtypes = [wintypes.HMODULE]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    k.EnumResourceNamesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, proc, ctypes.c_void_p]
    mod = k.LoadLibraryExW(str(exe), None, 0x2 | 0x20)  # LOAD_LIBRARY_AS_DATAFILE | AS_IMAGE_RESOURCE：不執行
    if not mod:
        return None

    def res(kind, name):
        h = k.FindResourceW(mod, name, kind)
        if not h:
            return None
        ptr, size = k.LockResource(k.LoadResource(mod, h)), k.SizeofResource(mod, h)
        return ctypes.string_at(ptr, size) if ptr and size else None

    try:
        names = []

        def first(m, t, name, lp):  # 只要第一組（主圖示），回傳 False 停止列舉
            names.append(name if name < 0x10000 else ctypes.wstring_at(name))
            return False
        cb = proc(first)
        k.EnumResourceNamesW(mod, RT_GROUP_ICON, cb, None)
        if not names:
            return None
        group = res(RT_GROUP_ICON, names[0] if isinstance(names[0], int) else ctypes.c_wchar_p(names[0]))
        if not group or len(group) < 6:
            return None
        count = struct.unpack_from("<H", group, 4)[0]
        icons = {}
        for i in range(count):
            icon_id = struct.unpack_from("<H", group, 6 + i * 14 + 12)[0]
            data = res(RT_ICON, icon_id)
            if data is None:
                return None
            icons[icon_id] = data
        return group, icons
    finally:
        k.FreeLibrary(mod)


def copy_icon(src_exe: Path, dst_exe: Path) -> bool:
    """把遊戲主程式的主圖示寫進啟動檔（成品裡的複本），讓檔案總管顯示同樣的圖示。只在 Windows 做，失敗回傳 False。"""
    icon = read_icon(src_exe)
    if not icon:
        return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.BeginUpdateResourceW.restype = wintypes.HANDLE
    k.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD,
                                  ctypes.c_char_p, wintypes.DWORD]
    k.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    group, icons = icon
    h = k.BeginUpdateResourceW(str(dst_exe), False)
    if not h:
        return False
    ok = all(k.UpdateResourceW(h, RT_ICON, i, 0, d, len(d)) for i, d in icons.items()) and \
        k.UpdateResourceW(h, RT_GROUP_ICON, 1, 0, group, len(group))
    return bool(k.EndUpdateResourceW(h, not ok)) and bool(ok)


def copy_icons(dest: Path, game: Path, langs) -> list[str]:
    """多語言輸出：把遊戲主程式的圖示寫進這次放進 dest 的啟動檔。回傳沒改成的啟動檔名（保留原本圖示）。"""
    exe = main_exe(game)
    names = [f"{exe.stem}_{SUFFIX.get(code, code)}.exe" for code in _langs(langs)]
    return [n for n in names if not copy_icon(exe, Path(dest) / n)]


def _rounded(code: str) -> Path | None:
    f = fontgen.BASE_DIR / f"GalTLRounded-{ROUNDED.get(code, 'TC')}.otf"
    return f if f.is_file() else None


def default_font(code: str) -> str:
    """沒填「遊戲用字型名稱」時的預設：內建圓體，沒建圓體時 Noto。"""
    return f"GalTL Rounded {ROUNDED.get(code, 'TC')}" if _rounded(code) else NOTO.get(code, NOTO["zh-Hant"])


def write_ini(dest: Path, game: Path, engine_cls, langs, mode: str, fonts: dict[str, str] | None = None) -> Path:
    """寫入（或合併）成品的 galtl_locale.ini（UTF-16：日文字型名與鍵值才讀得對）。fonts = {語言: 遊戲用字型名}。"""
    langs, fonts = _langs(langs), fonts or {}
    path = Path(dest) / INI
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str  # 保留大小寫：字型名是鍵
    if path.is_file():
        ini.read(path, encoding="utf-16")
    engine_ini = getattr(engine_cls, "compat_ini", {})
    values = {"locale": {"codepage": engine_ini.get("locale", {}).get("codepage", "932"),
                         "lang": langs[0] if mode == "single" else ""},
              "launcher": {"exe": main_exe(game).name},
              # 日文盡量比照原版：原字型（如 MS Gothic）這台電腦有就照用，沒有（繁中、簡中 Windows 預設沒有）才換圓體
              **{f"fonts.{lang}": {"*": fonts[lang]} if fonts.get(lang) else
                 {"?" if lang == "ja" else "*": default_font(lang)} for lang in langs},
              **({"fonts.ja": {"?": default_font("ja")}} if mode == "multi" and "ja" not in langs else {})}
    for sec, kv in [*engine_ini.items(), *values.items()]:
        if sec.startswith("fonts.") and ini.has_section(sec):
            ini.remove_section(sec)  # 字型整段重寫：舊的 * 留著會蓋過 ?
        if not ini.has_section(sec):
            ini.add_section(sec)
        for k, v in kv.items():
            ini[sec][k] = v
    with open(path, "w", encoding="utf-16") as f:
        ini.write(f, space_around_delimiters=False)
    return path
