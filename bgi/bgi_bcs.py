# -*- coding: utf-8 -*-
"""
BGI (Buriko General Interpreter / Ethornell) 编译脚本解包器
============================================================
处理 "BurikoCompiledScriptVer1.00" 格式的剧本文件（.arc 解包后无扩展名，
放在 original/ 目录）。操心術０ / 操心術∞ 共用这一份，靠参数区分。

文件结构
    0x00  0x1C   magic "BurikoCompiledScriptVer1.00\\0"
    0x1C  u32    header_size   -> 代码区起点 = 0x1C + header_size
    代码区       u32 指令流，指令结尾 0xF9 0xF4
    字符串池     CP932 明文，\\0 结尾

指令
    0x7F <str> <line>   行号信息（<str> = 字符串池基址，<line> = 源码行号）
    0x03 <str>          引用字符串池中的一个字符串
    0xF9 0xF4           代码区结束 / 字符串池开始

台词还原
    每条正文都是「push 说话人名 → push 正文 → call message」，同一个名字会被
    重复引用。按 refs 顺序走，用后一条引用判定类型：
        text -> message              旁白 / 无名字的台词
        name(text) -> text -> message 带说话人的台词
        其他                          参数（窗口位置「中」、人名注册等），丢弃

用法（在各自游戏目录下执行，脚本本体在 tool/bgi/）
    操心術０：
        cd 操心術０
        uv run --no-project python ../../../tool/bgi/bgi_bcs.py

    操心術∞：
        cd 操心術∞
        uv run --no-project python ../../../tool/bgi/bgi_bcs.py

    任意位置显式传参：
        uv run --no-project python tool/bgi/bgi_bcs.py <游戏>/original -o <游戏>/_unpacked

参数
    src                 剧本目录，默认 ./original
    -o, --out DIR       输出目录，默认 ./_unpacked
    -t, --title TEXT    汇总标题里的游戏名，默认取剧本目录的上一级目录名
    -p, --project TEXT  内部工程名，默认从 include 路径里自动读取
                        （形如 E:\\...\\SoushinjutsuMebius\\Script\\... 的那一段）
"""
import argparse
import json
import os
import re
import struct
import sys

MAGIC = b"BurikoCompiledScriptVer1.00\x00"
OP_LINE = 0x7F
OP_STR = 0x03
OP_END = 0xF9
OP_STRTAB = 0xF4

ASCII_IDENT = re.compile(rb"^[A-Za-z0-9_.\-+/~!@#$%^&*()\[\]{}<>,;:=|\\ ]+$")
INCLUDE_EXT = (b".bss", b".bsb", b".bcs", b".h")


class BcsError(Exception):
    pass


# ---------------------------------------------------------------- 解析
def find_strtab(data, base):
    """投票法定位字符串池：代码区里所有 `0x7F <v>` 的 v 取众数。"""
    votes = {}
    for off in range(base, len(data) - 8, 4):
        a, b = struct.unpack_from("<II", data, off)
        if a == OP_LINE and 0 < b < len(data) - base:
            votes[b] = votes.get(b, 0) + 1
    if not votes:
        raise BcsError("找不到 0x7F 行号指令，无法定位字符串池")
    return max(votes.items(), key=lambda kv: kv[1])[0]


def parse(path):
    data = open(path, "rb").read()
    if not data.startswith(MAGIC):
        raise BcsError("不是 BurikoCompiledScriptVer1.00")
    hdr = struct.unpack_from("<I", data, 0x1C)[0]
    base = 0x1C + hdr
    if base >= len(data):
        raise BcsError("header_size 越界")
    st = find_strtab(data, base)
    strtab = base + st

    # --- 字符串池 ---
    pool = []          # [(rel_offset, raw_bytes)]
    starts = {}
    i = strtab
    while i < len(data):
        if data[i] == 0:
            i += 1
            continue
        j = data.find(b"\x00", i)
        if j < 0:
            j = len(data)
        pool.append((i - base, data[i:j]))
        starts[i - base] = len(pool) - 1
        i = j + 1

    # --- 指令流 ---
    refs = []          # [(code_offset, str_offset, line)]
    line = 0
    off = base
    end = strtab - 4
    while off <= end:
        a = struct.unpack_from("<I", data, off)[0]
        if a == OP_LINE and off + 12 <= strtab:
            b, c = struct.unpack_from("<II", data, off + 4)
            if b == st:
                line = c
                off += 12
                continue
        if a == OP_STR and off + 8 <= strtab:
            b = struct.unpack_from("<I", data, off + 4)[0]
            if b in starts:
                refs.append((off - base, b, line))
                off += 8
                continue
        off += 4

    return {
        "data": data, "hdr": hdr, "base": base, "strtab": strtab,
        "st": st, "pool": pool, "refs": refs,
    }


def decode(raw):
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("cp932", "replace")


def classify(raw):
    low = raw.lower()
    if low.endswith(INCLUDE_EXT) or (b"." in raw and ASCII_IDENT.match(raw)
                                     and not raw.isdigit()):
        return "include"
    if ASCII_IDENT.match(raw):
        return "ident"
    return "text"


def visible(s):
    """把 BGI 的换行/制表转义成可读形式。"""
    return s.replace("\n", "\\n").replace("\t", "\\t")


# ---------------------------------------------------------------- 输出
def dump_one(path, outdir):
    name = os.path.basename(path)
    info = parse(path)
    data, base, strtab = info["data"], info["base"], info["strtab"]
    pool, refs = info["pool"], info["refs"]

    kinds = {}
    for o, raw in pool:
        kinds[o] = classify(raw)

    lines = []
    lines.append(f"; BGI compiled script : {name}")
    lines.append(f"; size       = {len(data)} (0x{len(data):X})")
    lines.append(f"; header     = 0x{info['hdr']:X}")
    lines.append(f"; code       = 0x{base:X} .. 0x{strtab:X}")
    lines.append(f"; strings    = {len(pool)}  @ 0x{strtab:X} (+0x{info['st']:X})")
    lines.append(f"; refs       = {len(refs)}")
    lines.append("")
    lines.append("=" * 78)
    lines.append("= 字符串池")
    lines.append("=" * 78)
    for o, raw in pool:
        lines.append(f"0x{o:06X}  {kinds[o]:7s}  {visible(decode(raw))}")

    lines.append("")
    lines.append("=" * 78)
    lines.append("= 引用序列（按代码顺序，[line] 为原始源码行号，>> 为命令/资源）")
    lines.append("=" * 78)
    pmap = dict(pool)
    for coff, soff, line in refs:
        tag = f"[{line:4d}]" if line else "[    ]"
        s = visible(decode(pmap[soff]))
        mark = ">>" if kinds[soff] != "text" else "  "
        lines.append(f"{tag} {mark} 0x{soff:06X}  {s}")

    with open(os.path.join(outdir, name + ".txt"), "w", encoding="utf-8",
              newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")

    # 纯剧本：按指令流引用顺序还原（说话人名会跟着每句台词重复出现）
    # 非剧情文件（其他组）保留全部文本，避免选择肢/UI 文本被过滤掉
    script = script_of(info, kinds, raw_all=(SCENE is None or group_of(name) == "其他"))
    return info, kinds, script


def script_of(info, kinds=None, msg_cmd="message", raw_all=False):
    """按引用顺序还原台词。

    BGI 的每条正文都是「先 push 说话人名，再 push 正文，再 call message」，
    同一个人名会被重复引用；若按字符串池去重输出，只有第一次会留下名字，
    后面所有台词都会丢失说话人。所以这里按 refs 顺序走，并用后一条引用来判定类型：

        text -> message            …… 旁白 / 无名字的台词
        name(text) -> text -> message …… 带说话人的台词
        其他（text -> stand/music/立绘 ID 等）不是台词，丢弃
                                    例如窗口位置「中」、人名注册「ともき/知樹」

    连续重复的同一串只保留一次（编译期重复引用造成）。
    """
    if kinds is None:
        kinds = {o: classify(r) for o, r in info["pool"]}
    pool = dict(info["pool"])
    refs = info["refs"]
    out, prev = [], None

    if raw_all:
        # 非剧情文件（flow / gallery / avgsystem）：选择肢、UI 文本不经过 message，
        # 按字符串池顺序原样输出
        return [(o, decode(raw)) for o, raw in info["pool"]
                if kinds[o] == "text"]

    def cmd_of(idx):
        if idx >= len(refs):
            return ""
        return decode(pool[refs[idx][1]])

    for i, (_, soff, _) in enumerate(refs):
        if kinds.get(soff) != "text":
            continue
        nxt_is_text = i + 1 < len(refs) and kinds.get(refs[i + 1][1]) == "text"
        if nxt_is_text:
            # 只有「名字 + 正文 + message」才算带说话人的台词；
            # 「名字 + 名字 + 立绘 ID」是人名注册，跳过
            if cmd_of(i + 2) != msg_cmd:
                continue
        elif cmd_of(i + 1) != msg_cmd:
            continue
        if soff == prev:
            continue
        out.append((soff, decode(pool[soff])))
        prev = soff
    return out


# ---- 游戏相关数据全部来自外部配置（见 config_soushinjutsu.json）----
CFG = {
    "entry_name": "main",
    "flow_prefix": "flow_",
    "scene_pattern": None,
    "extra_targets": [],
    "notes": {},
}
SCENE = None                     # 由 scene_pattern 编译，None = 不分组

FLOW_NOISE = "指定されたラベルは見つかりませんでした。"


def load_config(path):
    """读取本作配置：命名约定、流程入口、脚本注释。

    缺省时仍能解包：场景识别退化为「名字是否存在于输入目录」，
    章节分组关闭（全部归到「全部」），注释为空。
    """
    global SCENE
    if not path:
        return
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    for k in ("entry_name", "flow_prefix", "extra_targets", "notes"):
        if k in cfg:
            CFG[k] = cfg[k]
    CFG["scene_pattern"] = cfg.get("scene_pattern")
    SCENE = re.compile(CFG["scene_pattern"], re.I) if CFG["scene_pattern"] else None


def group_of(name):
    if SCENE is None:
        return "全部"
    m = SCENE.match(name)
    if not m:
        return "其他"
    groups = m.groups()
    head, digit, route = groups[0], groups[1], groups[2]
    return f"{head.upper()}{digit}" + (f"-{route.upper()}" if route else "")


def sort_key(name):
    if SCENE is None:
        return (0, 0, "", name)
    m = SCENE.match(name)
    if not m:
        return (999, 0, "", "", "")
    head, digit, route, num, suffix = m.groups()
    return (int(digit), (head.upper() != "S"), route,
            int(num), suffix)


def order_of_group(key):
    if key in ("全部", "其他"):
        return (0,) if key == "全部" else (999,)
    m = re.match(r"^([A-Z]+)(\d)(?:-([A-Z]))?$", key)
    if not m:
        return (998,)
    return (int(m.group(2)), m.group(1), m.group(3) or "")


def note_of(name):
    prefix = CFG["flow_prefix"]
    if prefix and name.startswith(prefix):
        return "流程跳转表，按顺序调用本章各场景"
    notes = CFG["notes"]
    return notes.get(name, "") or notes.get(group_of(name), "")


def slug(key):
    return key.lower().replace("-", "")


def build_flow(entries_map):
    """按「指令流引用顺序」还原流程（含选择肢），带源码行号。

    早期版本是拿字符串池顺序平铺的，分支完全看不出来——池里选项文本和场景名
    混在一条链上，还会把流程里没走到的串也列进去。改用 refs（代码顺序）后：

      * 同一行连续出现多个文本      = 一次选择（选项组）
      * 选择之后不同行上的场景调用  = 可能的分支

    BGI 的条件跳转指令没有解码，所以只能给出「选择之后有哪些分支」，
    不能断定「哪个选项走哪条」——那需要完整指令流解码。
    """
    names = [n for n in entries_map
             if n == CFG["entry_name"] or n.startswith(CFG["flow_prefix"])]
    names.sort(key=lambda n: (n != CFG["entry_name"], "badend" in n, n))
    out = []
    # 文件名大小写不一定和脚本里一致（S0_010 vs s0_010），统一小写比对；
    # 入口脚本本身不算「被调用」的目标
    known = {n.lower() for n in entries_map}
    known.discard(CFG["entry_name"].lower())
    extra = {t.lower() for t in CFG["extra_targets"]}
    prefix = CFG["flow_prefix"].lower()
    for name in names:
        info = entries_map[name]
        pool = dict(info["pool"])
        kinds = {o: classify(raw) for o, raw in info["pool"]}
        rows = []
        for _, soff, line in info["refs"]:
            raw = pool[soff]
            text = decode(raw)
            if kinds[soff] == "text":
                if text.strip() == FLOW_NOISE:
                    continue
                if rows and rows[-1]["line"] == line and rows[-1]["kind"] == "choice":
                    rows[-1]["text"].append(text)
                else:
                    rows.append({"line": line, "kind": "choice", "text": [text]})
            elif kinds[soff] == "ident":
                if text == "message":
                    # 文本紧跟 message = 提示语（不是选项）
                    if rows and rows[-1]["kind"] == "choice":
                        rows[-1]["kind"] = "prompt"
                elif (text.lower() in known or text.lower() in extra
                      or text.lower().startswith(prefix)):
                    rows.append({"line": line, "kind": "call", "text": [text]})
        if rows:
            out.append((name, rows))
    return out


def build_md(entries, flows, outdir, n_uniq=0, titles=None,
             game="", project=""):
    """entries: [(name, script)]"""
    titles = titles or {}
    groups = {}
    for name, script in entries:
        groups.setdefault(group_of(name), []).append((name, script))
    for k in groups:
        groups[k].sort(key=lambda x: sort_key(x[0]))

    order = sorted(groups, key=order_of_group)

    def title_of(name):
        # 场景标题是「…」开头的那条串，但它不是台词（不经过 message），
        # 所以在正文流里会被过滤掉，这里单独从字符串池取
        return titles.get(name, "")

    n_scene = sum(len(groups[k]) for k in order if k != "其他")
    n_text = sum(len(s) for _, s in entries)

    md = []
    md.append(f"# {game}　BGI 剧本汇总\n")
    md.append("> 源目录：`original/`　·　格式：`BurikoCompiledScriptVer1.00`"
              "（BGI / Ethornell 编译脚本）")
    tail = "　·　编码：CP932（Shift-JIS）"
    md.append(f"> 内部工程名：`{project}`{tail}" if project
              else f"> 编码：CP932（Shift-JIS）")
    md.append(f"> 正文场景：**{n_scene}** 个　·　台词行：**{n_text}** 行"
              f"（去重后 {n_uniq} 条字符串）")
    md.append("> 台词按指令流顺序还原，说话人名会随每句重复出现；"
              "「报告」为完整解析（字符串池 + 引用序列 + 原始行号）\n")

    # ---------- 章节结构 ----------
    md.append('<a id="structure"></a>\n')
    md.append("## 章节结构（由 flow 脚本还原）\n")
    md.append("`main` 是总入口，按顺序调用各章的 `flow_*` 脚本。下表按**指令流引用顺序**"
              "列出（`L` = 源码行号）：同一行出现多个文本就是一次选择，"
              "选择之后不同行上的场景调用即可能的分支。\n")
    md.append("> BGI 的条件跳转没有解码，只能看出「有哪些分支」，"
              "**看不出哪个选项走哪条**；要还原得先解出跳转指令。\n")
    for name, rows in flows:
        md.append(f"**{name}**\n")
        md.append("```text")
        for r in rows:
            ln = r["line"] or "--"
            if r["kind"] == "prompt":
                md.append("L%-4s 提示    %s" % (ln, " ／ ".join(r["text"])))
            elif r["kind"] == "choice":
                md.append("L%-4s 選択肢  %s" % (ln, " ／ ".join(r["text"])))
            else:
                md.append("L%-4s %s" % (ln, r["text"][0]))
        md.append("```\n")

    # ---------- 章节目录 ----------
    md.append('<a id="toc"></a>\n')
    md.append("## 章节目录\n")
    md.append("| 章节 | 范围 | 场景数 | 台词行 |")
    md.append("|:--|:--|--:|--:|")
    for k in order:
        rows = groups[k]
        md.append(f"| [{k}](#toc-{slug(k)}) | {rows[0][0]} ~ {rows[-1][0]} "
                  f"| {len(rows)} | {sum(len(s) for _, s in rows)} |")
    md.append("")

    # ---------- 快速跳转 ----------
    md.append("## 快速跳转\n")
    for k in order:
        rows = groups[k]
        md.append(f'<a id="toc-{slug(k)}"></a>\n')
        md.append(f"### {k}　（{len(rows)} 个）\n")
        md.append("| 场景 | 标题 / 说明 | 行数 | 报告 |")
        md.append("|:--|:--|--:|:--|")
        for name, script in rows:
            t = title_of(name) or note_of(name) or "—"
            md.append(f"| [{name}](#{name}) | {t} | {len(script)} "
                      f"| [txt]({name}.txt) |")
        md.append("")

    # ---------- 正文 ----------
    md.append("---\n")
    md.append("## 正文\n")
    for k in order:
        md.append(f"## {k}\n")
        for name, script in groups[k]:
            t = title_of(name)
            head = f"{name}　{t}" if t else name
            md.append(f'<a id="{name}"></a>\n')
            md.append(f"### {head}\n")
            note = note_of(name)
            sub = [f"{len(script)} 行", f"[完整报告]({name}.txt)", "[↑ 目录](#toc)"]
            if note:
                sub.insert(0, note)
            md.append("　·　".join(sub) + "\n")
            if script:
                md.append("```text")
                md.extend(visible(s) for _, s in script)
                md.append("```\n")
            else:
                md.append("_（无剧情文本）_\n")

    path = os.path.join(outdir, "_scenario.md")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(md))
    return path


def detect_project(targets):
    """从 include 路径里读出内部工程名，例如

        E:\\BusinessApp\\Ethornell\\SoushinjutsuMebius\\Script\\110_シナリオフロー\\main.bsb
                                    ^^^^^^^^^^^^^^^^^^^

    全路径只出现在 main / flow_* 这类流程文件里，普通场景里写的是 "S1_020.bss"
    这种短名，所以优先扫流程文件，找不到再回头扫全部。
    """
    pat = re.compile(r"\\([^\\/]+)\\Script\\", re.I)
    ordered = sorted(targets, key=lambda p: (os.path.basename(p) != "main",
                                             not os.path.basename(p).startswith("flow_"),
                                             p))
    for p in ordered:
        try:
            info = parse(p)
        except BcsError:
            continue
        for _, raw in info["pool"]:
            m = pat.search(decode(raw))
            if m:
                return m.group(1)
    return ""


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="bgi_bcs.py",
        description="BGI (BurikoCompiledScript) 剧本解包器")
    ap.add_argument("src", nargs="?", default="original",
                    help="剧本目录（默认 ./original）")
    ap.add_argument("-o", "--out", default="_unpacked",
                    help="输出目录（默认 ./_unpacked）")
    ap.add_argument("-t", "--title", default=None,
                    help="汇总标题里的游戏名（默认取剧本目录的上一级目录名）")
    ap.add_argument("-p", "--project", default=None,
                    help="内部工程名（默认从 include 路径自动读取）")
    ap.add_argument("--config", default=None,
                    help="本作配置 json（命名约定、流程入口、脚本注释）")
    args = ap.parse_args(argv)
    load_config(args.config)

    root = os.path.abspath(args.src)
    outdir = os.path.abspath(args.out)
    if not os.path.isdir(root):
        print(f"剧本目录不存在: {root}")
        return 1
    os.makedirs(outdir, exist_ok=True)

    targets = []
    for f in sorted(os.listdir(root)):
        p = os.path.join(root, f)
        if not os.path.isfile(p) or f.startswith("_"):
            continue
        with open(p, "rb") as fh:
            if fh.read(0x1C) == MAGIC:
                targets.append(p)

    if not targets:
        print("没有找到 BGI 编译脚本（BurikoCompiledScriptVer1.00）。")
        return 1

    game = args.title or os.path.basename(os.path.dirname(root.rstrip("\\/")))
    project = args.project if args.project is not None else detect_project(targets)
    print(f"标题     : {game}")
    print(f"工程名   : {project or '（未识别，可用 -p 指定）'}")
    print(f"剧本目录 : {root}")

    total_text = []
    infos = {}
    n_uniq = 0
    print(f"{'文件':20s} {'大小':>7s} {'字符串':>6s} {'引用':>6s} {'台词行':>6s}")
    for p in targets:
        name = os.path.basename(p)
        try:
            info, kinds, script = dump_one(p, outdir)
        except BcsError as e:
            print(f"{name:20s}  [!] {e}")
            continue
        ntext = sum(1 for o in kinds if kinds[o] == "text")
        n_uniq += ntext
        print(f"{name:20s} {len(info['data']):7d} {len(info['pool']):6d} "
              f"{len(info['refs']):6d} {len(script):6d}")
        total_text.append((name, script))
        infos[name] = info

    # 字符串清单（正文看 _scenario.md，不再另出 _scenario.txt）
    tsvp = os.path.join(outdir, "_strings.tsv")
    with open(tsvp, "w", encoding="utf-8", newline="\r\n") as t:
        t.write("文件\t偏移\t类型\t引用次数\t内容\n")
        # 按池去重，附引用次数（= 该串在剧本里出现多少行）
        for name, _ in total_text:
            info = infos[name]
            kinds = {o: classify(r) for o, r in info["pool"]}
            cnt = {}
            for _, soff, _ in info["refs"]:
                cnt[soff] = cnt.get(soff, 0) + 1
            for o, raw in info["pool"]:
                if kinds[o] == "text":
                    t.write(f"{name}\t0x{o:06X}\ttext\t{cnt.get(o, 0)}\t"
                            f"{visible(decode(raw))}\n")

    flows = build_flow(infos)
    titles = {}
    for name, _ in total_text:
        titles[name] = next((decode(raw) for _, raw in infos[name]["pool"]
                             if classify(raw) == "text"
                             and decode(raw).startswith("「")), "")
    n_all = sum(len(s) for _, s in total_text)
    mdp = build_md(total_text, flows, outdir, n_uniq, titles,
                   game=game, project=project)
    print(f"\n输出目录 : {outdir}")
    print(f"台词行数 : {n_all}（去重字符串 {n_uniq} 条）")
    print(f"Markdown : {mdp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
