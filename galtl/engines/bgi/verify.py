# -*- coding: utf-8 -*-
"""
解包质量核对（结论脚本）
------------------------
对 original/ 下所有 BGI 编译脚本做三项检查，结果同时写入 _verify.log：

  1. 清单：文件 -> 内部 .bsb 名 / 台词条数 / 场景标题
  2. 覆盖：字符串池里的文本串是否都被 0x03 指令引用到（应为 0 条未引用）
  3. 引用：池中形如 S1_010 / EP1_010 的标签是否有对应文件

本脚本与 bgi_bcs.py 同在 galtl/engines/bgi/，操心術０ / ∞ 共用，按当前工作目录读取剧本。

用法（在各自游戏目录下执行）
    操心術０：
        cd 操心術０
        uv run --no-project python <repo>/galtl/engines/bgi/verify.py

    操心術∞：
        cd 操心術∞
        uv run --no-project python <repo>/galtl/engines/bgi/verify.py

参数
    src            剧本目录，默认 ./original
    -o, --out FILE 结论文件，默认 ./_verify.log
"""
import argparse
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bgi", os.path.join(HERE, "bgi_bcs.py"))
bgi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bgi)

SCENE_RE = re.compile(r"^(.+?)_(\d+)([a-z]?)$", re.I)

out = []


def say(line=""):
    print(line)
    out.append(line)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="verify.py", description="BGI 剧本解包核对（操心術０ / ∞ 通用）")
    ap.add_argument("src", nargs="?", default="original",
                    help="剧本目录（默认 ./original）")
    ap.add_argument("-o", "--out", default="_verify.log",
                    help="结论文件（默认 ./_verify.log）")
    args = ap.parse_args(argv)

    src = os.path.abspath(args.src)
    outfile = os.path.abspath(args.out)
    if not os.path.isdir(src):
        print(f"剧本目录不存在: {src}")
        return 1
    files = sorted(os.listdir(src))
    names = {f.lower() for f in files}
    # 场景文件的前缀集合（s1 / ep2k …），用来把 BG01_0 这类素材名排除掉
    prefixes = {m.group(1).lower() for f in files
                if (m := SCENE_RE.match(os.path.splitext(f)[0]))}

    rows = []            # (file, internal, title, n_text)
    labels = {}          # label -> [引用它的文件]
    tot_text = tot_miss = 0
    misses = []

    for f in files:
        p = os.path.join(src, f)
        if not os.path.isfile(p):
            continue
        if open(p, "rb").read(0x1C) != bgi.MAGIC:
            continue
        info = bgi.parse(p)
        pool, refs = info["pool"], info["refs"]
        kinds = {o: bgi.classify(r) for o, r in pool}
        texts = [bgi.decode(r) for o, r in pool if kinds[o] == "text"]
        internal = bgi.decode(pool[0][1]) if pool else ""
        for o, r in pool:
            s = bgi.decode(r)
            m = SCENE_RE.match(s)
            if kinds[o] == "ident" and m and m.group(1).lower() in prefixes:
                labels.setdefault(s, []).append(f)
        referenced = {s for _, s, _ in refs}
        miss = [o for o in kinds if kinds[o] == "text" and o not in referenced]
        tot_text += len(texts)
        tot_miss += len(miss)
        if miss:
            misses.append((f, [(o, bgi.decode(dict(pool)[o])) for o in miss]))
        rows.append((f, internal, texts[0] if texts else "", len(texts)))

    say(f"{'文件':16s} {'台词':>5s}  内部名 / 标题")
    for f, internal, title, n in rows:
        say(f"{f:16s} {n:5d}  {internal}")
        if title:
            say(f"{'':16s} {'':5s}    {title[:56]}")

    say()
    say("=== 文本串覆盖 ===")
    say(f"文件数={len(rows)}  台词合计={tot_text}  未被引用={tot_miss}")
    for f, miss in misses:
        say(f"  [!] {f}: {len(miss)} 条未引用")
        for o, s in miss[:5]:
            say(f"      0x{o:06X} {s[:60]}")

    say()
    say("=== 跨文件标签引用 ===")
    bad = 0
    for label in sorted(labels):
        refs = labels[label]
        exists = label.lower() in names or any(label in r for r in refs)
        if not exists:
            bad += 1
        say(f"{label:12s} {'OK ' if exists else 'MISS'} <- {', '.join(sorted(set(refs)))}")
    say(f"\n标签合计={len(labels)}  缺失={bad}")

    with open(outfile, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(out) + "\n")
    print(f"\n结论写入: {outfile}")
    return 0 if (tot_miss == 0 and bad == 0) else 2


if __name__ == "__main__":
    sys.exit(main())
