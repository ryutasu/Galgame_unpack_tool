# -*- coding: utf-8 -*-
"""
BGI (Buriko General Interpreter / Ethornell) 编译脚本解包器
============================================================
处理 "BurikoCompiledScriptVer1.00" 格式的剧本文件（.arc 解包后无扩展名，
放在 original/ 目录）。操心術０ / 操心術∞ 共用这一份，靠参数区分。

文件结构
    0x00  0x1C   magic "BurikoCompiledScriptVer1.00\\0"
    0x1C  u32    header_size   -> 代码区起点 = 0x1C + header_size
    代码区       dword 记录流，结尾 0xF9 0xF4
    字符串池     CP932 明文，\\0 结尾

记录
    0x7F <池基址> <行号>   行号信息（3 个 dword）
    0x03 <字符串偏移>      引用字符串池中的一个字符串（2 个 dword）
    0xF9 0xF4              代码区结束 / 字符串池开始

选项
    菜单块模板（各作一致）：
        每项  10 0 04 0x20 11 2 4 03 <选项文本> 09 2
        收尾  3F 2 0x160
    bgi_vm 只做结构识别：列出菜单、选项、菜单后的场景/跳转候选。
    真正的分支语义在加密的 DSC 系统程序（scrslct._bp 等）里，见 README。

台词还原
    每条正文都是「push 说话人名 → push 正文 → call message」，同一个名字会被
    重复引用。按 refs 顺序走，用后一条引用判定类型：
        text -> message              旁白 / 无名字的台词
        name(text) -> text -> message 带说话人的台词
        其他                          参数（窗口位置「中」、人名注册等），丢弃

用法（在各自游戏目录下执行，脚本本体在 galtl/engines/bgi/）
    操心術０：
        cd 操心術０
        uv run --no-project python <repo>/galtl/engines/bgi/bgi_bcs.py

    操心術∞：
        cd 操心術∞
        uv run --no-project python <repo>/galtl/engines/bgi/bgi_bcs.py

    任意位置显式传参：
        uv run --no-project python galtl/engines/bgi/bgi_bcs.py <游戏>/original -o <游戏>/_unpacked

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

try:
    from . import bgi_vm          # 作为 galtl.engines.bgi 套件导入
except ImportError:
    import bgi_vm                 # 直接 python bgi_bcs.py 运行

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
    """path 可以是文件路径，也可以直接给 bytes（回写时用）。"""
    data = path if isinstance(path, bytes) else open(path, "rb").read()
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
    empties = set()    # 空字串的起點（连续 \0），也会被 0x03 引用
    i = strtab
    while i < len(data):
        if data[i] == 0:
            if i == strtab or data[i - 1] == 0:
                empties.add(i - base)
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
    erefs = []         # 指向空字串的引用，格式同 refs（回写时也要改偏移）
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
            if b in empties:
                erefs.append((off - base, b, line))
                off += 8
                continue
        off += 4

    return {
        "data": data, "hdr": hdr, "base": base, "strtab": strtab,
        "st": st, "pool": pool, "refs": refs, "erefs": erefs,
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

    同一行连续出现多个文本 = 一次选择（选项组）；选择之后不同行上的场景调用
    原来只能算可能的分支。现在再把菜单的 dispatch 挂到選択肢行上，直接给出
    「第 n 项 → 目标行 → 场景」；场景调用行也会反向标注来自哪个选项。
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
        # 把选项块的目标挂到对应的「選択肢」行上
        targets = {}
        for m in bgi_vm.find_menus(info):
            acts = bgi_vm.option_actions(info, m, known | extra)
            if acts:
                targets[m["line"]] = acts
        for row in rows:
            if row["kind"] in ("choice", "prompt") and row["line"] in targets:
                row["targets"] = targets[row["line"]]
        if rows:
            out.append((name, rows))
    return out


def build_md(entries, flows, outdir, n_uniq=0, titles=None,
             game="", project="", menus=None, sources=None,
             body_inserts=None):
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
              "列出（`L` = 源码行号）：`【选项】`行下面展开每个选项的目标行/场景，"
              "目标行本身标 `【选项 N 目标】`，dispatch 行单独标出。\n")
    flow_sources = {}
    for sname, rows in flows:
        for r in rows:
            for a in r.get("targets", []):
                for _, sc in a["scenes"]:
                    flow_sources.setdefault(sc.lower(), []).append(
                        (sname, a["index"], a["text"]))
    for name, rows in flows:
        line_map = {}

        def ent(ln):
            return line_map.setdefault(ln, {})

        for r in rows:
            ln = r["line"]
            if ln is None:
                continue
            d = ent(ln)
            if r["kind"] == "call":
                d.setdefault("calls", []).append(r["text"][0])
            elif r["kind"] == "prompt":
                d["prompt"] = r["text"]
            else:
                d.setdefault("choice", r["text"])
        for m in menus.get(name, []):
            acts = m.get("actions") or []
            d = ent(m["line"])
            d["menu"] = m
            if not acts:
                continue
            dl = acts[0].get("dispatch_line")
            if dl:
                ent(dl)["dispatch"] = True
            for a in acts:
                if a["line"]:
                    ent(a["line"]).setdefault("targets", []).append((m, a))
        md.append(f"**{name}**\n")
        md.append("```text")
        for ln in sorted(line_map):
            d = line_map[ln]
            lab = "L%-4s" % ln
            if d.get("menu"):
                m = d["menu"]
                md.append("%s 【选项】%s" % (
                    lab, " ／ ".join(t for _, t in m["opts"])))
                for a in m.get("actions") or []:
                    hint = a.get("hint") or ""
                    tail = ""
                    if a["scenes"] and not (
                            len(a["scenes"]) == 1
                            and a["scenes"][0][0] == a["line"]):
                        tail = " → " + " ／ ".join(
                            "%s（L%d）" % (s, l2) for l2, s in a["scenes"])
                    md.append("         %d. %s → L%s%s%s" % (
                        a["index"], a["text"], a["line"] or "?",
                        ("（%s）" % hint) if hint else "", tail))
                continue
            if d.get("prompt"):
                md.append("%s 提示    %s" % (lab, " ／ ".join(d["prompt"])))
            elif d.get("choice"):
                md.append("%s 選択肢  %s" % (lab, " ／ ".join(d["choice"])))
            if d.get("dispatch"):
                md.append("%s 【dispatch】比较选项结果并跳转" % lab)
            if d.get("targets"):
                names = "、".join("选项 %d（%s）" % (a["index"], a["text"])
                                 for _, a in d["targets"])
                if d.get("calls"):
                    body = " ／ ".join(d["calls"])
                else:
                    body = d["targets"][0][1].get("hint") or ""
                md.append("%s 【%s 目标】%s" % (lab, names, body or "—"))
            elif d.get("calls"):
                src = flow_sources.get(d["calls"][0].lower())
                note = ""
                if src:
                    note = "   ← 选项 %s" % "、".join(
                        "%d（%s）" % (i, t) for _, i, t in src[:2])
                md.append("%s %s%s" % (lab, " ／ ".join(d["calls"]), note))
        md.append("```\n")

    # ---------- 选项块（结构识别） ----------
    if menus:
        md.append('<a id="menus"></a>\n')
        md.append("## 选项与跳转\n")
        md.append("每张表读作一条链：\n")
        md.append("- **选择点行**：选项文本所在的源码行（`L21`）")
        md.append("- **dispatch 行**：引擎比较选择结果、执行跳转的源码行（`L38`）")
        md.append("- **跳转偏移 / 跳转行**：编译后的目标地址，以及它对应的源码行")
        md.append("- **场景（行）**：该路径随后调用的场景脚本及源码行\n")
        md.append("> `L` 是编译时写入的源码行号；`.bcs` 里没有源码文本，"
                  "括号里的内容由工具按记录还原（调用场景 / 写变量 / 跳转）。\n")
        for name in sorted(menus):
            for idx, m in enumerate(menus[name], 1):
                md.append(f"### {name}　选择点 {idx}\n")
                if "actions" not in m:
                    md.append(f"- 选择点行：L{m['line']}")
                    md.append("- dispatch：未识别，只能给候选")
                    md.append("- 菜单后场景候选：%s" % (
                        " ／ ".join("L%d %s" % (ln, s)
                                   for ln, s in m["scenes"]) or "—"))
                    md.append("")
                    continue
                dline = m["actions"][0].get("dispatch_line")
                opts = " / ".join(t for _, t in m["opts"])
                md.append(f"- 选择点行：L{m['line']}（选项：{opts}）　·　"
                          f"dispatch 行：L{dline if dline else '?'}"
                          f"（比较选项结果并跳转）\n")
                md.append("| # | 选项 | 跳转偏移 | 跳转行（内容） | 场景（行） | 写入 |")
                md.append("|--:|---|---|--:|---|---|")
                for a in m["actions"]:
                    toff = "0x%X" % a["target"] if a["target"] is not None else "—"
                    scene = " ／ ".join("%s（L%d）" % (s, ln)
                                       for ln, s in a["scenes"]) or "—"
                    act = " ／ ".join("0x%X=%d" % (var, val)
                                     for var, val in a["writes"]) or "—"
                    hint = a.get("hint") or ""
                    lcell = ("L%d（%s）" % (a["line"], hint) if hint
                             else ("L%d" % a["line"] if a["line"] else "—"))
                    md.append("| %d | %s | %s | %s | %s | %s |" % (
                        a["index"], a["text"], toff, lcell, scene, act))
                md.append("")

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
            for flow_name, mline, opts, dline in (
                    body_inserts or {}).get(name.lower(), []):
                md.append(f"#### 【选项出现】{flow_name} L{mline}\n")
                for o in opts:
                    md.append("- %d. %s → %s%s" % (
                        o["index"], o["text"], o["links"],
                        ("　" + o["note"]) if o.get("note") else ""))
                md.append("> dispatch 行 L%s；选择后进入对应目标场景。\n"
                          % (dline or "?"))
            md.append(f'<a id="{name}"></a>\n')
            md.append(f"### {head}\n")
            note = note_of(name)
            sub = [f"{len(script)} 行", f"[完整报告]({name}.txt)", "[↑ 目录](#toc)"]
            src = (sources or {}).get(name.lower())
            if src:
                sub.insert(0, "来自 " + "、".join(
                    "%s L%d 选项 %d（%s）" % x for x in src[:2]))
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
    # ---------- 选项块（结构识别）----------
    known = {n.lower() for n in infos} | {t.lower()
                                          for t in CFG["extra_targets"]}
    menus = {}
    flow_rows = []
    cond_rows = []
    scene_sources = {}
    for name, info in infos.items():
        ms = bgi_vm.find_menus(info)
        if not ms:
            continue
        conds = bgi_vm.flag_conditions(info)
        for var, val, tgt, ln in conds:
            line, start, end = bgi_vm.line_of(info, tgt)
            scenes = bgi_vm.scan_range(info, start, end,
                                       known)["scenes"] if start is not None else []
            cond_rows.append((name, var, val, ln,
                              " ／ ".join(s for _, s in scenes)))
        items = []
        for m in ms:
            acts = bgi_vm.option_actions(info, m, known)
            if acts:
                items.append({"line": m["line"], "opts": m["opts"],
                              "actions": acts})
                for a in acts:
                    for _, sc in a["scenes"]:
                        scene_sources.setdefault(sc.lower(), []).append(
                            (name, m["line"], a["index"], a["text"]))
                    if a["scenes"]:
                        scene_line = a["scenes"][0][0]
                        scene_name = " ／ ".join(s for _, s in a["scenes"])
                    else:
                        scene_line = "—"
                        scene_name = "—"
                    action = " ／ ".join("0x%X=%d" % (var, val)
                                        for var, val in a["writes"]) or "—"
                    hint = a.get("hint") or ""
                    flow_rows.append((name, m["line"],
                                      a.get("dispatch_line") or "—",
                                      a["index"], a["text"],
                                      "0x%X" % a["target"] if a["target"]
                                      is not None else "—",
                                      a["line"] or "—", hint or "—",
                                      scene_line, scene_name, action))
                continue
            # 没有 dispatch：退回「候选」模式
            t = bgi_vm.menu_targets(info, m, known)
            items.append({"line": m["line"], "opts": m["opts"],
                          "scenes": t["scenes"], "jumps": t["jumps"]})
            scenes = " ／ ".join("L%d %s" % (ln, s) for ln, s in t["scenes"])
            for n, (_, text) in enumerate(m["opts"], 1):
                flow_rows.append((name, m["line"], "—", n, text, "—", "—",
                                  "—", "—", scenes or "—",
                                  "（未识别 dispatch）"))
        menus[name] = items
    # 把选项块插到正文里：锚点是第一个可解析的目标场景
    flow_names = {n for n, _ in flows}
    scene_names = {n.lower() for n in infos}
    rows_by_flow = {n: rows for n, rows in flows}

    def first_scene(fname, depth=0):
        if depth > 3:
            return None
        for r in rows_by_flow.get(fname, []):
            if r["kind"] != "call":
                continue
            t = r["text"][0].lower()
            if t in flow_names:
                hit = first_scene(t, depth + 1)
                if hit:
                    return hit
            elif t in scene_names:
                return t
        return None

    body_inserts = {}
    for name, items in menus.items():
        for it in items:
            acts = it.get("actions")
            if not acts:
                continue
            anchor = None
            for a in acts:
                for _, sc in a["scenes"]:
                    sl = sc.lower()
                    if sl in flow_names:
                        anchor = first_scene(sl)
                    elif sl in scene_names:
                        anchor = sl
                    if anchor:
                        break
                if anchor:
                    break
            if not anchor:
                continue
            opts = []
            for a in acts:
                parts = []
                for _, sc in a["scenes"]:
                    sl = sc.lower()
                    if sl in flow_names:
                        fs = first_scene(sl)
                        parts.append("[%s → %s](#%s)" % (sc, fs, fs)
                                     if fs else sc)
                    elif sl in scene_names:
                        parts.append("[%s](#%s)" % (sc, sl))
                    else:
                        parts.append(sc)
                note = ""
                if a.get("line"):
                    note = "目标行 L%d" % a["line"]
                    if a.get("hint"):
                        note += "（%s）" % a["hint"]
                opts.append({"index": a["index"], "text": a["text"],
                             "links": " ／ ".join(parts) or "—",
                             "note": note})
            body_inserts.setdefault(anchor, []).append(
                (name, it["line"], opts, acts[0].get("dispatch_line")))
    flowp = os.path.join(outdir, "_flow.tsv")
    with open(flowp, "w", encoding="utf-8", newline="\r\n") as t:
        t.write("脚本\t选择点行\tdispatch行\t选项序号\t选项文本"
                "\t跳转偏移\t跳转行\t跳转行内容\t场景行\t场景\t动作\n")
        for row in flow_rows:
            t.write("\t".join(str(x) for x in row) + "\n")
    condp = os.path.join(outdir, "_conditions.tsv")
    with open(condp, "w", encoding="utf-8", newline="\r\n") as t:
        t.write("脚本\t变量\t值\t目标行\t后续场景\n")
        for row in cond_rows:
            t.write("\t".join(str(x) for x in row) + "\n")

    titles = {}
    for name, _ in total_text:
        titles[name] = next((decode(raw) for _, raw in infos[name]["pool"]
                             if classify(raw) == "text"
                             and decode(raw).startswith("「")), "")
    n_all = sum(len(s) for _, s in total_text)
    mdp = build_md(total_text, flows, outdir, n_uniq, titles,
                   game=game, project=project, menus=menus,
                   sources=scene_sources, body_inserts=body_inserts)
    print(f"\n输出目录 : {outdir}")
    print(f"台词行数 : {n_all}（去重字符串 {n_uniq} 条）")
    print(f"Markdown : {mdp}")
    if flow_rows:
        print(f"选项块   : {flowp}（{len(flow_rows)} 行）")
    else:
        print("选项块   : 未识别到菜单")
    return 0


if __name__ == "__main__":
    sys.exit(main())
