"""免轉區輸出：把相容元件（compat/）放進「輸出完整遊戲」的成品。

成品配置（一份多語言）：
    原版檔案（不覆蓋）、<代理名>.dll、galtl_locale.ini、<exe>_JP/_CHT/_CHS.exe 啟動檔、
    fonts/（內建圓體 GalTL Rounded，見 packaging/build_rounded_font.py）、lang/<語言>/（這個專案的成品與 font/ 裡的字型）
不同語言的專案依序輸出到同一個資料夾，就得到一份多語言版；ini 會合併，不覆蓋其他語言。
單一語言版：ini 的 lang 寫死、不放啟動檔，雙擊原版 exe 就是該語言。

元件二進位只在 Windows 版內附：建置時由 compat\\build.bat 產生，包成 compat_bin.zip
（PyInstaller 會分析資料夾裡的 DLL 相依並把轉送字串當路徑而失敗，所以用 zip 包起來），用到時解到暫存資料夾。
從原始碼執行時也可以直接放在 compat_bin/。
"""
from __future__ import annotations

import configparser
import hashlib
import re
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


def files(game: Path, engine_cls, lang: str, mode: str, font_dir: Path | None) -> dict[str, Path]:
    """要放進成品的元件檔案 {相對路徑: 來源}（不含 ini 與這個專案的成品）。"""
    exe = main_exe(game)
    if exe is None:
        raise ValueError(f"在 {game} 找不到遊戲主程式（.exe）")
    bins = bin_dir()
    out = {engine_cls.compat_proxy: bins / engine_cls.compat_proxy}
    if mode == "multi":
        for code in ("ja", lang):
            out[f"{exe.stem}_{SUFFIX.get(code, code)}.exe"] = bins / LAUNCHER
    base = fontgen.BASE_DIR
    for code in ("ja", lang) if mode == "multi" else (lang,):  # 預設字型私有載入，玩家不必安裝
        f = _rounded(code)
        if f:
            out[f"fonts/{f.name}"] = f
            out[f"fonts/{ROUNDED_LICENSE}"] = base / ROUNDED_LICENSE
        elif (base / fontgen.BASE_FONT).is_file():  # 從原始碼執行、沒建圓體時退回 Noto
            out[f"fonts/{fontgen.BASE_FONT}"] = base / fontgen.BASE_FONT
            out[f"fonts/{fontgen.BASE_LICENSE}"] = base / fontgen.BASE_LICENSE
    if font_dir and font_dir.is_dir():  # 專案 font/ 的字型（借字字型或自備字型）只給這個語言私有載入
        for f in sorted(font_dir.rglob("*")):
            if f.is_file() and (f.suffix.lower() in FONT_EXT or f.name.upper().startswith("OFL")):
                out[f"lang/{lang}/fonts/{f.name}"] = f
    return out


def _rounded(code: str) -> Path | None:
    f = fontgen.BASE_DIR / f"GalTLRounded-{ROUNDED.get(code, 'TC')}.otf"
    return f if f.is_file() else None


def default_font(code: str) -> str:
    """沒填「遊戲用字型名稱」時的預設：內建圓體，沒建圓體時 Noto。"""
    return f"GalTL Rounded {ROUNDED.get(code, 'TC')}" if _rounded(code) else NOTO.get(code, NOTO["zh-Hant"])


def write_ini(dest: Path, game: Path, engine_cls, lang: str, mode: str, font_name: str = "") -> Path:
    """寫入（或合併）成品的 galtl_locale.ini（UTF-16：日文字型名與鍵值才讀得對）。"""
    path = Path(dest) / INI
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str  # 保留大小寫：字型名是鍵
    if path.is_file():
        ini.read(path, encoding="utf-16")
    engine_ini = getattr(engine_cls, "compat_ini", {})
    values = {"locale": {"codepage": engine_ini.get("locale", {}).get("codepage", "932"),
                         "lang": lang if mode == "single" else ""},
              "launcher": {"exe": main_exe(game).name},
              # 日文盡量比照原版：原字型（如 MS Gothic）這台電腦有就照用，沒有（繁中、簡中 Windows 預設沒有）才換圓體
              f"fonts.{lang}": {"*": font_name} if font_name else
              {"?" if lang == "ja" else "*": default_font(lang)},
              **({"fonts.ja": {"?": default_font("ja")}} if mode == "multi" and lang != "ja" else {})}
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
