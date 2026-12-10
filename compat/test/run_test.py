"""備好測試用的「遊戲資料夾」並執行 ansi_test.exe。

    python run_test.py <ansi_test.exe> <相容元件 dll> <字型檔> [--as winmm.dll] [--wine]
    python run_test.py <ansi_test.exe> <version.dll> <字型檔> --as version.dll --qlie
    python run_test.py <ansi_test.exe> <version.dll> <字型檔> --as version.dll --kirikiri

--qlie：ini 用 QLIE 引擎的 compat_ini（不接管碼頁、路徑照 ACP），檢查 QLIE 的封包轉向與逐字畫字。
--kirikiri：ini 用 KiriKiri 引擎的 compat_ini（一律照 ACP、W->A 紀錄、W 版轉向），檢查標題、選單、字型名與 patch.xp3 轉向。

資料夾名稱含日文（ゲーム），內含 galtl_locale.ini（UTF-16）、lang\\zh-Hant\\ 轉向檔與借字表、fonts\\。
先跑一次有元件的版本（全部要過），再跑一次沒有元件的對照組（必須失敗）。
"""
import argparse
import configparser
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INI = """[locale]
codepage=932
lang=zh-Hant
log=1
font_weight=700

[fonts]
ＭＳ ゴシック=Arial

[fonts.zh-Hant]
ＭＳ ゴシック=Noto Sans CJK TC
?=Noto Sans CJK TC

[save]
dirs=UserData
"""


def engine_ini(name: str) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    if name == "qlie":
        from galtl.engines.qlie.engine import QlieEngine as cls
    else:
        from galtl.engines.kirikiri.engine import KiriKiriEngine as cls
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read_dict({**cls.compat_ini, "fonts": {"ＭＳ ゴシック": "Noto Sans CJK TC"}})
    ini["locale"].update({"lang": "zh-Hant", "log": "1"})
    ini["locale"].setdefault("codepage", "932")
    buf = io.StringIO()
    ini.write(buf, space_around_delimiters=False)
    return buf.getvalue()


def layout_kirikiri(game: Path) -> None:
    (game / "galtl_locale.ini").write_text(engine_ini("kirikiri"), encoding="utf-16")
    (game / "patch.xp3").write_bytes(b"ja")
    (game / "lang" / "zh-Hant" / "patch.xp3").write_bytes(b"zh")
    (game / "lang" / "zh-Hant" / "only_zh.xp3").write_bytes(b"zh")


def layout_qlie(game: Path) -> None:
    (game / "galtl_locale.ini").write_text(engine_ini("qlie"), encoding="utf-16")
    (game / "café.txt").write_bytes(b"acp")
    for d in (game / "GameData", game / "lang" / "zh-Hant" / "GameData"):
        d.mkdir(parents=True, exist_ok=True)
    (game / "GameData" / "data0.pack").write_bytes(b"ja")
    (game / "GameData" / "data5.pack").write_bytes(b"ja")
    (game / "lang" / "zh-Hant" / "GameData" / "data5.pack").write_bytes(b"zh")


def layout(root: Path, exe: Path, dll: Path | None, dll_as: str, font: Path) -> Path:
    game = root / "ゲーム"
    (game / "lang" / "zh-Hant").mkdir(parents=True)
    (game / "fonts").mkdir()
    shutil.copy(exe, game / exe.name)
    if dll:
        shutil.copy(dll, game / dll_as)
    shutil.copy(font, game / "fonts" / font.name)
    (game / "galtl_locale.ini").write_text(INI, encoding="utf-16")  # 帶 BOM，GetPrivateProfileStringW 才讀得懂日文
    (game / "data.txt").write_bytes(b"ja")
    (game / "base_only.txt").write_bytes(b"base")
    (game / "lang" / "zh-Hant" / "data.txt").write_bytes(b"zh")
    (game / "lang" / "zh-Hant" / "galtl_charmap.json").write_text(
        json.dumps({"们": "亜"}, ensure_ascii=False, indent=1), encoding="utf-8")
    return game


def run(game: Path, exe_name: str, wine: bool, args=()) -> int:
    cmd = (["wine"] if wine else []) + [str(game / exe_name), *args]
    p = subprocess.run(cmd, cwd=game, capture_output=True, text=True, errors="replace")
    print(p.stdout)
    log = game / "galtl_locale.log"
    if log.is_file():
        print("--- galtl_locale.log ---")
        print(log.read_text(encoding="utf-8", errors="replace"))
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exe", type=Path)
    ap.add_argument("dll", type=Path)
    ap.add_argument("font", type=Path)
    ap.add_argument("--as", dest="dll_as", default="winmm.dll")
    ap.add_argument("--wine", action="store_true")
    ap.add_argument("--qlie", action="store_true")
    ap.add_argument("--kirikiri", action="store_true")
    a = ap.parse_args()
    args = ["qlie"] if a.qlie else ["kirikiri"] if a.kirikiri else []
    with tempfile.TemporaryDirectory() as t:
        games = [layout(Path(t) / k, a.exe, dll, a.dll_as, a.font) for k, dll in (("on", a.dll), ("off", None))]
        for g in games:
            if a.qlie:
                layout_qlie(g)
            elif a.kirikiri:
                layout_kirikiri(g)
        print("== with compat dll ==")
        rc = run(games[0], a.exe.name, a.wine, args)
        print("== control: without compat dll (must fail) ==")
        rc_off = run(games[1], a.exe.name, a.wine, args)
    if rc != 0:
        print(f"FAILED: {rc} check(s) failed with compat dll")
        return 1
    if rc_off == 0:
        print("FAILED: control passed without compat dll; the test proves nothing")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
