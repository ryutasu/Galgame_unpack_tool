"""備好測試用的「遊戲資料夾」並執行 ansi_test.exe。

    python run_test.py <ansi_test.exe> <相容元件 dll> <字型檔> [--as winmm.dll] [--wine]

資料夾名稱含日文（ゲーム），內含 galtl_locale.ini（UTF-16）、lang\\zh-Hant\\ 轉向檔與借字表、fonts\\。
先跑一次有元件的版本（全部要過），再跑一次沒有元件的對照組（必須失敗）。
"""
import argparse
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


def run(game: Path, exe_name: str, wine: bool) -> int:
    cmd = (["wine"] if wine else []) + [str(game / exe_name)]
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
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as t:
        print("== with compat dll ==")
        rc = run(layout(Path(t) / "on", a.exe, a.dll, a.dll_as, a.font), a.exe.name, a.wine)
        print("== control: without compat dll (must fail) ==")
        rc_off = run(layout(Path(t) / "off", a.exe, None, a.dll_as, a.font), a.exe.name, a.wine)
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
