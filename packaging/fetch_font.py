"""下載內建字型到 galtl/tools/fonts/：底字型 Noto Sans CJK（思源黑體），以及免轉區輸出可選的
小賴字體、悠哉字體、霞鶩文楷（全部 SIL OFL 1.1，原檔不修改，授權檔一起下載、隨成品附上）。

Windows 版建置時執行；從原始碼使用的人也可以自己跑一次，「產生借字字型」就不必另外找字型檔。
版本與雜湊固定：上游換檔時這裡會報錯，不會默默打包進別的檔案。

    python packaging/fetch_font.py
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

TAG = "Sans2.004"
BASE = f"https://raw.githubusercontent.com/notofonts/noto-cjk/{TAG}"
FILES = {  # 存檔名: (網址, sha256)
    "NotoSansCJK-Regular.ttc": (f"{BASE}/Sans/OTC/NotoSansCJK-Regular.ttc",
                                "b76b0433203017ca80401b2ee0dd69350349871c4b19d504c34dbdd80541690a"),
    "OFL.txt": (f"{BASE}/LICENSE", "6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2"),
}
GH, RAW = "https://github.com/lxgw", "https://raw.githubusercontent.com/lxgw"
FILES.update({  # 可選字型（galtl.tools.compat.FONT_CHOICES）
    "Xiaolai-Regular.ttf": (f"{GH}/kose-font/releases/download/v3.126/Xiaolai-Regular.ttf",
                            "e2f68daf0e72777a8cf58bc83de1b98634b251e537ddbfca24b0ae50d1802da2"),
    "OFL-Xiaolai.txt": (f"{RAW}/kose-font/v3.126/OFL.txt",
                        "0df7e09be4c2c850a48bd8beb9cd64b343aad49cd5d3f6cfb2ad2e3d28a56ca4"),
    "Yozai-Medium.ttf": (f"{GH}/yozai-font/releases/download/v0.868/Yozai-Medium.ttf",
                         "05f50f252b45197d0d6148a4abc3e37c7cd4cfdf03c955b57c25d53d924f835f"),
    "OFL-Yozai.txt": (f"{RAW}/yozai-font/v0.868/OFL.txt",
                      "86b3a0b5162848503241d80ea9a309a6459690ba7dc547940758a6a689a53b02"),
    "LXGWWenKaiTC-Medium.ttf": (f"{GH}/LxgwWenkaiTC/releases/download/v1.530/LXGWWenKaiTC-Medium.ttf",
                                "649efd8516f42d36eacc05480d5dbd2713fb28fbd2bbee8ea76fc40875045c49"),
    "OFL-LXGWWenKaiTC.txt": (f"{RAW}/LxgwWenkaiTC/v1.530/OFL.txt",
                             "1a13783bf4337242834b60309cdcdbeb566ae3f923576fdbba8b78db9d174def"),
    "LXGWWenKai-Medium.ttf": (f"{GH}/LxgwWenKai/releases/download/v1.530/LXGWWenKai-Medium.ttf",
                              "f4b8a34d1f838fe411540cb7c97b1c384ac9738a876c4104500bc42508b2312a"),
    "OFL-LXGWWenKai.txt": (f"{RAW}/LxgwWenKai/v1.530/OFL.txt",
                           "1a25e35da1031c6c3436fde545bb9cb5aca954e9873afe510c834b8b79bd21a0"),
})
DEST = Path(__file__).resolve().parent.parent / "galtl" / "tools" / "fonts"


def main() -> int:
    DEST.mkdir(exist_ok=True)
    for name, (url, sha) in FILES.items():
        dst = DEST / name
        if dst.is_file() and hashlib.sha256(dst.read_bytes()).hexdigest() == sha:
            continue
        data = urllib.request.urlopen(url, timeout=120).read()
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            print(f"{name}: sha256 mismatch {got} (expected {sha})", file=sys.stderr)
            return 1
        dst.write_bytes(data)
        print(f"{name}: {len(data):,} bytes")  # 只印 ASCII：Windows 主控台是 cp1252
    return 0


if __name__ == "__main__":
    sys.exit(main())
