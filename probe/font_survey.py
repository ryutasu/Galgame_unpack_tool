import json, os, sys, urllib.request, hashlib
from fontTools.ttLib import TTFont
TOK = os.environ["GH_TOKEN"]
WANT = {"lxgw/kose-font": "Xiaolai-Regular.ttf", "lxgw/yozai-font": "Yozai-Medium.ttf",
        "lxgw/LxgwWenkaiTC": "LXGWWenKaiTC-Medium.ttf", "lxgw/LxgwWenKai": "LXGWWenKai-Medium.ttf"}
def sets():
    out = {}
    for name, codec, lo in (("cp950", "cp950", 0x40), ("GB2312", "gb2312", 0xA1)):
        s = set()
        for a in range(0x81, 0xFF):
            for b in range(lo, 0xFF):
                try: c = bytes((a, b)).decode(codec)
                except UnicodeDecodeError: continue
                if len(c) == 1 and not 0xE000 <= ord(c) <= 0xF8FF: s.add(c)
        out[name] = s
    return out
S = sets()
for repo, name in WANT.items():
    rel = json.load(urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers={"Authorization": f"Bearer {TOK}"})))
    a = next(a for a in rel["assets"] if a["name"] == name)
    data = urllib.request.urlopen(a["browser_download_url"]).read()
    open(name, "wb").write(data)
    cmap = TTFont(name).getBestCmap()
    miss = {k: " ".join(f"U+{ord(c):04X}" for c in sorted(s) if ord(c) not in cmap) for k, s in S.items()}
    print(repo, rel["tag_name"], a["browser_download_url"], hashlib.sha256(data).hexdigest(), len(data), "default_branch?", miss)
