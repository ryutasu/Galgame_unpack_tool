# -*- coding: utf-8 -*-
"""KiriKiri+PSB (M2 psbfile) 编译剧本台词提取。

适用: scn/*.txt.scn 这类 PSB 容器剧本（FreeMote PsbDecompile 还原成 JSON）。
JSON 结构（本类格式的通用约定，见 galtl/engines/emote/README.md）:
    scenes[]                    按源文件里的段落顺序排列
      .label                    段落标签（*start / *dummy1 / *dummyselect1 / *xxxx_nn）
      .texts[]                  一条文本 = [说话人, 分隔符, 正文, 语音|None, 字号, env, ...(游戏自己的去标签副本)]
      .lines                    指令流（本工具只消费它做 seladd 兜底解析）
    selects: scenelist.json 里的选项菜单，挂在 (storage, "*dummyselect1") 上

用法（从工作区根目录）:
    python galtl/engines/emote/extract_scn_text.py <游戏目录> [--freemote FREEMOTE_DIR]
                                             [--json-dir DIR] [--scn-dir DIR] [--out DIR] [--no-tsv]

外部工具 FreeMote（PsbDecompile）不在本目录，来源见 README.md，用 --freemote 手动指定其解压根目录
（内含 PsbDecompile.exe）。<游戏目录>/_json 已存在时跳过反编译，不需要 --freemote。

输入:  <游戏目录>/scn/*.scn            PSB 剧本（--freemote 时自动反编译）
       <游戏目录>/_json/*.json         PsbDecompile 产物（*.txt.json 为剧本，scenelist.json 为场景登记）
       <游戏目录>/scenario/!scnlist.txt 路由顺序（CP932，可选，没有就按文件名排序）
输出:  <游戏目录>/script_text/_scenario.md   汇总正文
       <游戏目录>/script_text/_strings.tsv   索引（file/scene/idx/speaker/voice/text）
       <游戏目录>/script_text/<name>.txt     单文件明细

纯标准库。文本清洗规则用「游戏自带的去标签副本」（9 元素条目的 [8]）校验。
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

# 文本内标签
RE_RUBY = re.compile(r"\[[ぁ-んァ-ンー・]+\]")      # [きり]桐 —— 送り仮名 ruby，保留括号后的汉字
RE_PCT = re.compile(r"%[^%;]*;")                    # %p-1; / %fＭＳ ゴシック; / %fuser; —— 等待与字体切换
RE_BSTAG = re.compile(r"\\[a-zA-Z]")                # \k \n —— KAG 风格控制符


def clean_text(s):
    r"""游戏自带去标签副本 [8] 的等价实现: ruby 留汉字、去 % 标签、\k 删除、\n 换行。

    唯一差别: 游戏的 [8] 会把 \n 直接删掉（阅读历史里重新折行），这里保留为真实换行，
    所以校验时两边都先把换行去掉再比。
    """
    s = RE_RUBY.sub("", s)
    s = RE_PCT.sub("", s)
    s = s.replace("\\k", "").replace("\\n", "\n")
    return s


def iter_voice(entry):
    """t[3] 里的语音文件名（可能多条）。"""
    v = entry[3] if len(entry) > 3 else None
    if isinstance(v, list):
        names = [d.get("voice") for d in v if isinstance(d, dict) and d.get("voice")]
        if names:
            return "+".join(names)
    return ""


def selects_from_scenelist(sl_list):
    """{(storage, target): [ {text, target}, ... ]}"""
    out = {}
    for e in sl_list:
        sel = e.get("selects")
        if sel:
            out[(e.get("storage"), e.get("target"))] = [
                {"text": s.get("text", ""), "target": s.get("target", "")} for s in sel
            ]
    return out


RE_SELADD = re.compile(r'text\s*=\s*"([^"]*)"\s+target\s*=\s*"?([^\s"\]]+)"?')


def selects_from_lines(lines):
    """兜底: 从 *dummyselect1 场景的 lines 里抠 [seladd text=.. target=..]。"""
    out = []
    for l in lines:
        for m in RE_SELADD.finditer(l if isinstance(l, str) else json.dumps(l, ensure_ascii=False)):
            out.append({"text": m.group(1), "target": m.group(2)})
    return out


def read_scnlist(path):
    """!scnlist.txt (CP932) -> [(route, [file, ...]), ...]；解析失败返回 []。"""
    try:
        raw = path.read_bytes().decode("cp932", errors="replace")
    except OSError:
        return []
    routes, cur = [], None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("\t"):
            name = line.strip()
            if cur is not None and name:
                routes[-1][1].append(name)
        else:
            routes.append((line.strip().rstrip(":"), []))
            cur = routes[-1]
    return [(r, f) for r, f in routes if f]


def run_decompile(freemote_dir, scn_dir, json_dir):
    """调 FreeMote 的 PsbDecompile 把 scn 目录反编译成 JSON。"""
    exe = Path(freemote_dir) / "PsbDecompile.exe"
    if not exe.is_file():
        sys.exit(f"ERROR: {exe} 不存在——--freemote 要指向 FreeMote 解压根目录（内含 PsbDecompile.exe）")
    if not (Path(freemote_dir) / "lib").is_dir():
        print("WARN: FreeMote 目录下没有 lib/，PsbDecompile 可能起不来（.config 要求 probing privatePath=lib）")
    json_dir.mkdir(parents=True, exist_ok=True)
    print(f"decompiling: {scn_dir} -> {json_dir}")
    r = subprocess.run([str(exe), str(scn_dir), "-o", str(json_dir)])
    if r.returncode != 0:
        sys.exit(f"ERROR: PsbDecompile 退出码 {r.returncode}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game_dir", help="游戏目录（内含 scn/ 或 _json/）")
    ap.add_argument("--freemote", default=None, metavar="DIR",
                    help="FreeMote 解压根目录（内含 PsbDecompile.exe + lib/）；_json 缺失时用它反编译")
    ap.add_argument("--scn-dir", default=None, help="PSB 剧本目录（默认 <game_dir>/scn）")
    ap.add_argument("--json-dir", default=None, help="PsbDecompile 产物目录（默认 <game_dir>/_json）")
    ap.add_argument("--out", default=None, help="输出目录（默认 <game_dir>/script_text）")
    ap.add_argument("--no-tsv", action="store_true", help="不写 _strings.tsv")
    args = ap.parse_args()

    game = Path(args.game_dir)
    json_dir = Path(args.json_dir) if args.json_dir else game / "_json"
    out_dir = Path(args.out) if args.out else game / "script_text"
    if not json_dir.is_dir():
        # 没有 _json 就现场反编译，必须给出 FreeMote 路径
        if not args.freemote:
            sys.exit(f"ERROR: {json_dir} 不存在。用 --freemote 指定 FreeMote 解压根目录（内含 PsbDecompile.exe），"
                     f"或先用 PsbDecompile 自行反编译 scn/ 到 _json/（来源见 galtl/engines/emote/README.md）")
        scn_dir = Path(args.scn_dir) if args.scn_dir else game / "scn"
        if not scn_dir.is_dir():
            sys.exit(f"ERROR: {scn_dir} 不存在——没有可反编译的 PSB 剧本目录")
        run_decompile(args.freemote, scn_dir, json_dir)
    if not json_dir.is_dir():
        sys.exit(f"ERROR: {json_dir} 不存在")

    scenelist = json_dir / "scenelist.json"
    sel_map = {}
    if scenelist.is_file():
        with open(scenelist, encoding="utf-8") as f:
            sel_map = selects_from_scenelist(json.load(f).get("list", []))

    scripts = sorted(json_dir.glob("*.txt.json"))
    if not scripts:
        sys.exit(f"ERROR: {json_dir} 里没有 *.txt.json")

    # 文件顺序: !scnlist.txt 的路由分组优先，落单的追加到「その他」
    order, route_of = [], {}
    for route, files in read_scnlist(game / "scenario" / "!scnlist.txt"):
        for name in files:
            if name not in route_of:
                route_of[name] = route
                order.append(name)
    rest = [p.name[:-5] for p in scripts if p.name[:-5] not in route_of]  # 去掉 .json
    if rest:
        order += rest
        route_of.update({n: "その他" for n in rest})
    name_set = {p.name[:-5] for p in scripts}
    order = [n for n in order if n in name_set]

    out_dir.mkdir(parents=True, exist_ok=True)
    tsv_rows = ["file\tscene\tidx\tspeaker\tvoice\ttext"]
    stats, problems = [], []

    for name in order:
        with open(json_dir / f"{name}.json", encoding="utf-8") as f:
            data = json.load(f)
        chunks = [f"## {name}"]  # 单文件明细 & 汇总的文件小节
        route = route_of.get(name, "")
        if route:
            chunks[0] = f"## {name}（{route}）"
        n_line = 0
        for scene in data.get("scenes", []):
            label = scene.get("label", "?")
            texts = [t for t in scene.get("texts", []) if isinstance(t, list) and len(t) > 2]
            sel = sel_map.get((data.get("name"), label))
            if sel is None and not texts:  # scenelist 缺席时从 lines 抠选项
                sel = selects_from_lines(scene.get("lines", [])) or None
            body = []
            for t in texts:
                spk, txt = t[0], t[2]
                if not isinstance(txt, str):
                    problems.append(f"{name}/{label}: 非字符串文本 {txt!r}")
                    continue
                if spk:
                    body.append(f"{spk}：{clean_text(txt)}")
                else:
                    body.append(clean_text(txt))
                n_line += 1
                tsv_rows.append("\t".join(
                    [name, label, str(len(tsv_rows) - 1), spk or "", iter_voice(t), clean_text(txt).replace("\n", "\\n")]))
            if sel:
                opts = "\n".join(f"  {i}. {o['text']} → {o['target']}" for i, o in enumerate(sel, 1))
                body.append(f"【选项】\n{opts}")
            if body:
                chunks.append(f"【{label}】\n" + "\n".join(body))
        stats.append((name, route, n_line, sum(len(s.get('texts', [])) for s in data.get('scenes', []))))
        (out_dir / f"{name}.txt").write_text("\n\n".join(chunks) + "\n", encoding="utf-8")

    # 汇总: 按路由分组
    parts = [
        "# 発情スイッチ ～美姉妹が催眠術に堕ちた先～ 台词汇总\n",
        "- 来源: `scn/*.txt.scn`（KiriKiri+psbfile，PSB 容器）→ FreeMote PsbDecompile → 本文件",
        "- 工具: `galtl/engines/emote/`（PsbDecompile + extract_scn_text.py），明细见游戏目录 README.md",
        f"- 文件数 {len(stats)}，文本条数 {sum(s[2] for s in stats)}\n",
    ]
    cur_route = None
    for name, route, n, _ in stats:
        if route != cur_route:
            parts.append(f"\n# {route}\n")
            cur_route = route
        parts.append((out_dir / f"{name}.txt").read_text(encoding="utf-8"))
    parts.append("")  # 尾换行
    (out_dir / "_scenario.md").write_text("\n".join(parts), encoding="utf-8")
    if not args.no_tsv:
        (out_dir / "_strings.tsv").write_text("\n".join(tsv_rows) + "\n", encoding="utf-8")

    # 校验 1: 清洗结果 vs 游戏自带去标签副本 [8]
    ok = bad = 0
    diffs = []
    for p in scripts:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        for scene in data.get("scenes", []):
            for t in scene.get("texts", []):
                if isinstance(t, list) and len(t) >= 9 and isinstance(t[8], str) and isinstance(t[2], str):
                    mine = clean_text(t[2]).replace("\n", "")
                    if mine == t[8].replace("\n", ""):
                        ok += 1
                    else:
                        bad += 1
                        if len(diffs) < 5:
                            diffs.append((p.name, t[2], mine, t[8]))
    # 校验 2: !scnlist 里列了但 _json 缺的
    missing = [n for n in route_of if n not in name_set]

    print(f"files: {len(stats)}, text lines: {sum(s[2] for s in stats)}")
    for name, route, n, total in stats:
        flag = "" if n == total else f"  (skipped {total - n})";
        print(f"  {name:14s} {route:8s} {n}{flag}")
    print(f"clean-check vs game's own strip: ok={ok} bad={bad}")
    for name, raw, mine, ref in diffs:
        print(f"  DIFF {name}\n    raw : {raw!r}\n    mine: {mine!r}\n    ref : {ref!r}")
    if missing:
        print(f"WARN 在 !scnlist 里但 _json 缺失: {missing}")
    if problems:
        print("WARN 文本异常:")
        for x in problems[:10]:
            print("  ", x)


if __name__ == "__main__":
    main()
