"""下載內建底字型（Noto Sans CJK = 思源黑體，SIL OFL 1.1）到 galtl/tools/fonts/。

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
