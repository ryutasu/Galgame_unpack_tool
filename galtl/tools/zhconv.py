"""簡繁轉換與偵測（OpenCC）：輸出另一種中文、機翻轉繁都用這裡。

只轉譯文文字，控制碼（\\n、<...>、{...}、%x 等）原樣保留。
"""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

HANT, HANS = "zh-Hant", "zh-Hans"
# idiom=True 連用語一起換（軟體/软件）；False 只換字形
MODES = {(HANS, HANT): ("s2twp", "s2t"), (HANT, HANS): ("tw2sp", "t2s")}
# 同 mt._CODE，但 \w 只算 ASCII：「%s網路」的「網路」是譯文
CODE = re.compile(r"\\\w+|<[^<>\n]+>|\{[^{}\n]+\}|%\w+", re.ASCII)


@lru_cache(maxsize=None)
def opencc(mode: str):
    import opencc as _cc
    return _cc.OpenCC(mode).convert


def convert(text: str, src: str, dst: str, idiom: bool = True) -> str:
    """src、dst 是 zh-Hant / zh-Hans；相同時原樣回傳。"""
    if src == dst or not text:
        return text
    conv = opencc(MODES[(src, dst)][0 if idiom else 1])
    out, pos = [], 0
    for m in CODE.finditer(text):
        out += [conv(text[pos:m.start()]), m.group()]
        pos = m.end()
    out.append(conv(text[pos:]))
    return "".join(out)


def detect(texts) -> tuple[str | None, int, int]:
    """(較可能的語言, 只屬繁體的字數, 只屬簡體的字數)；兩邊都是 0 時語言為 None。"""
    freq = Counter(c for t in texts for c in t if "㐀" <= c <= "鿿")
    t2s, s2t = opencc("t2s"), opencc("s2t")
    hant = sum(n for c, n in freq.items() if t2s(c) != c)
    hans = sum(n for c, n in freq.items() if s2t(c) != c)
    return (HANT if hant > hans else HANS if hans > hant else None), hant, hans
