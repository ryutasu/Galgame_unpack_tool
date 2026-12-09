# -*- coding: utf-8 -*-
"""
LC-ScriptEngine (Nexton LikeC) 编译脚本解包器
==============================================
处理 `.SNX` 脚本（大催眠 / Liquid / NEXTON 系）。`.arc`/`lcsebody1` 解包后
得到的就是这种文件。

文件结构
    0x00  u32 func_count     指令条数
    0x04  u32 text_len       文本区长度
    0x08  func_count × 12 字节，每条 = { u32 op, u32 arg1, u32 arg2 }
          文本区：重复 { u32 len(含结尾 NUL), CP932 bytes }

指令语义（本工具用到的部分）
    0x11 arg1=2 arg2=<off>   push 文本区里 offset=<off> 的字符串
    0x11 arg1=0 arg2=<int>   push 整数
    0x0D arg1=44             显示消息（前面 push 的文本 = 正文）
    0x0D arg1=93             选项菜单条目（ChoiceMenuReady）
    0x0F / 0x0C / 0x08 / 0x15 … 控制/跳转/演出，未完整解码

文本串格式
    名字（可空） + 0x01 + 正文 + 0x02 + 0x03 + 0x00
    名字是说话人（无名字 = 旁白）；0x02/0x03 是消息结束标记。

选项
    在 `0D 93` 之前 push 的字符串就是菜单条目，格式同样是「前缀 + 0x01 + 显示文本」。
    大催眠里前缀是「一日目」「エンディング」「第一章」这类分组名，按前缀分组
    即可还原出每个菜单的所有选项。

用法
    uv run --no-project python galtl/engines/lcse/lcse.py "大催眠/original" \
        -o "大催眠/_unpacked" --config galtl/engines/lcse/config_daisaimin.json

参数
    src                 剧本目录（默认 ./original）
    -o, --out DIR       输出目录（默认 ./_unpacked）
    -t, --title TEXT    汇总标题（默认取剧本目录的上一级目录名）
    --config FILE       本作配置 json（章节注释等，可省略）
"""
import argparse
import json
import os
import struct
import sys

MSG_CALL = 44
CHOICE_CALL = 93
PUSH_STR = 0x11


class LcseError(Exception):
    pass


# ---------------------------------------------------------------- 解析
def load_config(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse(path):
    data = open(path, "rb").read()
    if len(data) < 8:
        raise LcseError("文件太短")
    func_count, text_len = struct.unpack_from("<II", data, 0)
    base = 8 + func_count * 12
    if base + text_len != len(data):
        raise LcseError(
            f"头校验失败：8 + {func_count}*12 + {text_len} != {len(data)}")

    funcs = [struct.unpack_from("<III", data, 8 + i * 12)
             for i in range(func_count)]

    strings = []          # [(rel_offset, raw_bytes)]
    off = base
    while off < len(data):
        ln = struct.unpack_from("<I", data, off)[0]
        raw = data[off + 4:off + 4 + ln]
        strings.append((off - base, raw))
        off += 4 + ln

    return {
        "name": os.path.basename(path),
        "size": len(data),
        "funcs": funcs,
        "strings": strings,
        "smap": {rel: raw for rel, raw in strings},
    }


def decode(raw):
    return raw.decode("cp932", errors="replace")


def split_text(raw):
    """名字 + 0x01 + 正文 + 0x02 0x03 + NUL → (name, body)。"""
    i = raw.find(b"\x01")
    if i >= 0:
        name = raw[:i]
        body = raw[i + 1:]
    else:
        name = b""
        body = raw
    body = body.rstrip(b"\x00")
    while body and body[-1] in (2, 3):
        body = body[:-1]
    return decode(name), decode(body)


def escape_controls(s):
    return "".join(c if c >= " " else f"<{ord(c):02x}>" for c in s)


def is_ascii(raw):
    return all(b < 0x80 for b in raw)


def pick_texts(smap, offsets):
    """消息/选项的 push 里有语音文件名和正文两类（都是 arg1=2）。

    取非 ASCII 的那些当正文；如果全是 ASCII（例如「プロローグ」这种纯英文
    标题不会出现，但保险），就原样返回。
    """
    jp = [o for o in offsets if not is_ascii(smap[o])]
    return jp if jp else offsets


def analyze(info):
    """按指令顺序还原消息/选项，并给字符串分类。"""
    funcs = info["funcs"]
    smap = info["smap"]
    tsv_kind = {rel: "unused" for rel, _ in info["strings"]}
    events = []
    pushes = []                 # 当前 call 之前 push 的 (arg1, arg2)
    line_no = 0
    choices = []                # [(prefix, body)]

    for op, a, b in funcs:
        if op == PUSH_STR:
            pushes.append((a, b))
            continue
        if op == 0x0F:
            # 0x0F 的 arg1 疑似源码行号，记下来仅供排查
            line_no = a
            continue
        if op != 0x0D:
            continue

        texts = [bb for (aa, bb) in pushes if aa == 2 and bb in smap]
        if a == MSG_CALL:
            for off in pick_texts(smap, texts):
                name, body = split_text(smap[off])
                tsv_kind[off] = "message"
                events.append({"kind": "message", "line": line_no,
                               "name": name, "body": escape_controls(body)})
        elif a == CHOICE_CALL:
            for off in pick_texts(smap, texts):
                prefix, body = split_text(smap[off])
                tsv_kind[off] = "choice"
                body = escape_controls(body)
                choices.append((prefix, body))
                events.append({"kind": "choice", "line": line_no,
                               "prefix": prefix, "body": body})
        else:
            for off in texts:
                if tsv_kind.get(off) == "unused":
                    tsv_kind[off] = "resource"
        pushes = []

    # 未被 44/93 引用的字符串（资源名、配置等）
    for rel, raw in info["strings"]:
        if tsv_kind.get(rel) == "unused":
            tsv_kind[rel] = "resource"

    return events, choices, tsv_kind


def group_choices(choices):
    """按「0x01 前的前缀」分组，保持首次出现顺序。"""
    order = []
    groups = {}
    for prefix, body in choices:
        if prefix not in groups:
            groups[prefix] = []
            order.append(prefix)
        groups[prefix].append(body)
    return [(p, groups[p]) for p in order]


# ---------------------------------------------------------------- 导出
def render_file(info, events, choices, tsv_kind, outdir):
    lines = [f"# {info['name']}  (size={info['size']}, "
             f"funcs={len(info['funcs'])}, strings={len(info['strings'])})", ""]
    lines.append("## 文本串")
    for rel, raw in info["strings"]:
        kind = tsv_kind[rel]
        name, body = split_text(raw)
        shown = escape_controls(body)
        if name:
            shown = f"{name}：{shown}"
        lines.append(f"{rel:6} [{kind}] {shown}")
    if choices:
        lines.append("")
        lines.append("## 选项（按菜单前缀分组）")
        for prefix, bodies in group_choices(choices):
            lines.append(f"[{prefix or '（无前缀）'}]")
            for b in bodies:
                lines.append(f"  - {b}")
    path = os.path.join(outdir, info["name"] + ".txt")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines))
    return path


def render_scenario(parsed, outdir, title, cfg):
    n_msg = sum(1 for _, ev, _, _ in parsed for e in ev
                if e["kind"] == "message")
    n_choice = sum(len(bodies) for _, _, ch, _ in parsed
                   for _, bodies in group_choices(ch))

    md = []
    md.append(f"# {title}　LC-ScriptEngine 剧本汇总\n")
    md.append("> 格式：LC-ScriptEngine / Nexton LikeC `.SNX`"
              "　·　编码：CP932（Shift-JIS）")
    md.append(f"> 文件：**{len(parsed)}** 个　·　消息：**{n_msg}** 条"
              f"　·　选项：**{n_choice}** 个")
    md.append("> 文本串格式：`说话人 + \\x01 + 正文 + \\x02\\x03`；无说话人即旁白。"
              "选项按 `\\x01` 前的菜单前缀分组。\n")

    md.append("## 文件索引\n")
    md.append("| 文件 | 指令 | 消息 | 选项 | 明细 |")
    md.append("|:--|--:|--:|--:|:--|")
    for info, ev, ch, _ in parsed:
        n_m = sum(1 for e in ev if e["kind"] == "message")
        n_c = sum(len(b) for _, b in group_choices(ch))
        md.append(f"| [{info['name']}](#{info['name']}) | {len(info['funcs'])} "
                  f"| {n_m} | {n_c} | [txt]({info['name']}.txt) |")
    md.append("")

    # 选项一览
    md.append("## 选项一览\n")
    md.append("| 文件 | 菜单 | 选项 |")
    md.append("|:--|:--|:--|")
    for info, ev, ch, _ in parsed:
        for prefix, bodies in group_choices(ch):
            md.append(f"| {info['name']} | {prefix or '—'} "
                      f"| {' ／ '.join(bodies)} |")
    md.append("")

    md.append("---\n")
    md.append("## 正文\n")
    notes = cfg.get("notes", {})
    for info, events, choices, _ in parsed:
        md.append(f'<a id="{info["name"]}"></a>\n')
        md.append(f"### {info['name']}\n")
        note = notes.get(info["name"], "")
        sub = [f"{len(info['funcs'])} 指令", f"[明细]({info['name']}.txt)"]
        if note:
            sub.insert(0, note)
        md.append("　·　".join(sub) + "\n")

        groups = group_choices(choices)
        group_index = {p: i for i, (p, _) in enumerate(groups)}
        emitted = set()
        segments = []
        cur = []

        def flush():
            if cur:
                segments.append(("text", list(cur)))
                cur.clear()

        for e in events:
            if e["kind"] == "message":
                text = (f"{e['name']}：{e['body']}" if e["name"]
                        else e["body"])
                if text:
                    cur.append(text)
                continue
            prefix = e.get("prefix", "")
            gi = group_index.get(prefix)
            if gi is None or gi in emitted:
                continue
            emitted.add(gi)
            flush()
            segments.append(("choice", groups[gi]))
        flush()

        if not segments:
            md.append("_（无正文）_\n")
        for kind, payload in segments:
            if kind == "text":
                md.append("```text")
                md.extend(payload)
                md.append("```\n")
            else:
                prefix, bodies = payload
                md.append("**【选择肢】"
                          + (f"　{prefix}" if prefix else "") + "**\n")
                for k, b in enumerate(bodies, 1):
                    md.append(f"{k}. {b}")
                md.append("")

    path = os.path.join(outdir, "_scenario.md")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(md))
    return path


def render_tsv(parsed, outdir):
    path = os.path.join(outdir, "_strings.tsv")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("file\toffset\tkind\tspeaker\ttext\n")
        for info, events, choices, tsv_kind in parsed:
            for rel, raw in info["strings"]:
                name, body = split_text(raw)
                text = escape_controls(body).replace("\t", "\\t")
                f.write(f"{info['name']}\t{rel}\t{tsv_kind[rel]}\t"
                        f"{name}\t{text}\n")
    return path


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="lcse.py", description="LC-ScriptEngine (.SNX) 剧本解包器")
    ap.add_argument("src", nargs="?", default="original",
                    help="剧本目录（默认 ./original）")
    ap.add_argument("-o", "--out", default="_unpacked",
                    help="输出目录（默认 ./_unpacked）")
    ap.add_argument("-t", "--title", default=None,
                    help="汇总标题（默认取剧本目录的上一级目录名）")
    ap.add_argument("--config", default=None, help="本作配置 json")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    if not os.path.isdir(args.src):
        ap.error(f"找不到剧本目录：{args.src}")
    title = args.title or os.path.basename(
        os.path.dirname(os.path.abspath(args.src)))
    os.makedirs(args.out, exist_ok=True)

    parsed = []
    failures = []
    for name in sorted(os.listdir(args.src)):
        path = os.path.join(args.src, name)
        if not os.path.isfile(path):
            continue
        try:
            info = parse(path)
        except LcseError as e:
            failures.append((name, str(e)))
            continue
        events, choices, tsv_kind = analyze(info)
        parsed.append((info, events, choices, tsv_kind))

    for info, events, choices, tsv_kind in parsed:
        render_file(info, events, choices, tsv_kind, args.out)
    md_path = render_scenario(parsed, args.out, title, cfg)
    tsv_path = render_tsv(parsed, args.out)

    print(f"解析 {len(parsed)} 个脚本，跳过 {len(failures)} 个")
    for name, err in failures:
        print(f"  跳过 {name}: {err}")
    print(f"输出：{md_path}")
    print(f"      {tsv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
