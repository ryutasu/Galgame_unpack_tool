"""組出給使用者實測的「放課後 1（BGI）試用包」：

    python make_bundle.py <build 資料夾> <字型資料夾> <輸出資料夾>

內容：winmm.dll、galtl_locale.ini（UTF-16，BGI 預設值）、fonts\\（GalTL Rounded TC 圓體與 OFL）、試用說明.txt。
"""
import shutil
import sys
from pathlib import Path

INI_BGI = """[locale]
codepage=932
lang=
log=1

[fonts]
*=GalTL Rounded TC

[save]
dirs=UserData
"""


def main(argv):
    build, fonts, out = map(Path, argv[1:4])
    if out.exists():
        shutil.rmtree(out)
    (out / "fonts").mkdir(parents=True)
    shutil.copy(build / "winmm.dll", out)
    shutil.copy(fonts / "GalTLRounded-TC.otf", out / "fonts")
    shutil.copy(fonts / "OFL-ResourceHanRounded.txt", out / "fonts")
    (out / "galtl_locale.ini").write_text(INI_BGI, encoding="utf-16")
    guide = (Path(__file__).parent / "試用說明.md").read_text(encoding="utf-8")
    (out / "試用說明.txt").write_text(guide, encoding="utf-8-sig")  # 帶 BOM，記事本才不會亂碼
    print("bundle ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
