# -*- coding: utf-8 -*-
"""
DxLib MED (MDE0) 编译脚本解包器
================================
处理 サイミンＺ 这类 "DxLib + Fudegaki" 引擎的剧本。资源在 md_scr.med
（magic "MDE0"）里，条目未压缩；脚本本体是「16 字节头 + 加密体」。

脚本结构
    0x00  u32 total_size      = 文件长度 - 0x10
    0x04  u32 code_len        代码区长度（末尾有一个 0x00 终止字节）
    0x08  u16 string_count
    0x0A  u16 label_count
    0x10  code[code_len]
          u16 label_offsets[label_count]
          string_count 个 NUL 结尾 CP932 字符串
          label_count 个 NUL 结尾标签名

加密（Fudegaki）
    从 0x10 开始，逐字节：
        data[i] += key[i % len(key)]
    i 是**文件绝对偏移**；サイミンＺ 的 key = "saiminz201411"。

指令
    指令头 4 字节：u16 行号, u8 A, u8 opcode
    操作数 = A-1 字节。代码区末尾单独一个 0x00 结束。

    已确认的 opcode（本工具用到的）：
        0x01  u16 字符串索引   显示正文
        0x0D  s16 字符串索引   设置说话人（0xFFFF = 清空）
        0x14  u16 字符串索引   语音 ID（如 TUB_0001）
        0x0A  u16 字符串索引   选项文本（后面跟 0x06/0x1B）
        0x1B  u16 字符串索引   跳转目标脚本
    说话人/语音只在紧跟的下一句正文生效（显示后清空）。

用法
    uv run --no-project python galtl/engines/med/med.py "サイミンＺ/original" \
        -o "サイミンＺ/_unpacked" --config galtl/engines/med/config_saiminz.json
"""
import argparse
import json
import os
import re
import struct
import sys

HEADER = 0x10
DEFAULT_KEY = b""
RUBY_RE = re.compile(r"\[~[^\]]*\]")
JP_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uff66-\uff9f]")

# 指令 opcode
OP_TEXT = 0x01
OP_NAME = 0x0D
OP_VOICE = 0x14
OP_SELECT = 0x0A
OP_JUMP = 0x1B


class MedError(Exception):
    pass


# ---------------------------------------------------------------- 解析
def load_config(path):
    if not path:
        return {"key": ""}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def decrypt(data, key):
    if not key:
        raise MedError("缺少 key（--config 里配置）")
    buf = bytearray(data)
    n = len(key)
    for i in range(HEADER, len(buf)):
        buf[i] = (buf[i] + key[i % n]) & 0xFF
    return bytes(buf)


def parse(path, key):
    data = open(path, "rb").read()
    if len(data) < HEADER:
        raise MedError("文件太短")
    total, code_len = struct.unpack_from("<II", data, 0)
    if total + HEADER != len(data):
        raise MedError("头长度校验失败：dword0 + 0x10 != 文件长度")
    body = decrypt(data, key)
    str_count, label_count = struct.unpack_from("<HH", body, 8)

    code = body[HEADER:HEADER + code_len]
    off = HEADER + code_len + 2 * label_count
    if off > len(body):
        raise MedError("label 表越界")

    label_offsets = [struct.unpack_from("<H", body, HEADER + code_len + 2 * i)[0]
                     for i in range(label_count)]

    strings = []
    for _ in range(str_count):
        end = body.find(b"\x00", off)
        if end < 0:
            raise MedError("字符串表未按 NUL 结束")
        strings.append(body[off:end])
        off = end + 1

    labels = []
    for _ in range(label_count):
        end = body.find(b"\x00", off)
        if end < 0:
            raise MedError("标签表未按 NUL 结束")
        labels.append(body[off:end])
        off = end + 1

    if off != len(body):
        raise MedError(f"解析结束位置 {off} != 文件长度 {len(body)}")

    return {
        "path": path,
        "name": os.path.basename(path),
        "size": len(data),
        "code": code,
        "strings": strings,
        "labels": labels,
    }


def parse_code(code):
    """解析指令：u16 line | u8 A | u8 op | (A-1) 字节操作数。

    代码区末尾有一个 0x00 终止字节，不算指令。
    """
    ins = []
    pos = 0
    n = len(code)
    while pos + 4 <= n:
        line = code[pos] | (code[pos + 1] << 8)
        a = code[pos + 2]
        op = code[pos + 3]
        if a < 1 or op > 0x6E:
            break
        size = 3 + a
        if pos + size > n:
            break
        ins.append((line, op, code[pos + 4:pos + size]))
        pos += size
    return ins


def u16(ops, at=0):
    if len(ops) < at + 2:
        return None
    return ops[at] | (ops[at + 1] << 8)


def u16s(ops, at=0):
    v = u16(ops, at)
    if v is None:
        return None
    return v - 0x10000 if v & 0x8000 else v


def decode(raw):
    return raw.decode("cp932", errors="replace")


def clean_text(s):
    """去掉 ruby 标记：[~　み]美 -> 美。"""
    return RUBY_RE.sub("", s)


def is_ascii(raw):
    return all(b < 0x80 for b in raw)


# ---------------------------------------------------------------- 分析
def analyze(info):
    """按指令流还原消息和选项。

    返回 (events, kinds)：
        events  = [{kind:'message', speaker, voice, text, line} |
                   {kind:'choice', label, target, line}]  （按指令顺序）
        kinds   = {字符串索引: 'message'|'speaker'|'voice'|'choice'|
                               'choice_target'|'resource'}
    """
    ins = parse_code(info["code"])
    ss = [decode(x) for x in info["strings"]]
    n = len(ss)
    kinds = {}
    events = []
    speaker = None
    voice = None

    def note(idx, kind):
        if 0 <= idx < n:
            prev = kinds.get(idx)
            rank = {"message": 5, "choice": 4, "speaker": 3,
                    "voice": 2, "choice_target": 2, "resource": 1}
            if prev is None or rank[kind] > rank[prev]:
                kinds[idx] = kind

    for i, (line, op, ops) in enumerate(ins):
        if op == OP_NAME and len(ops) >= 2:
            idx = u16(ops)
            if idx == 0xFFFF:
                speaker = None
            elif idx < n:
                speaker = clean_text(ss[idx])
                note(idx, "speaker")
        elif op == OP_VOICE and len(ops) >= 2:
            idx = u16(ops)
            if idx == 0xFFFF:
                voice = None
            elif idx < n:
                voice = clean_text(ss[idx])
                note(idx, "voice")
        elif op == OP_TEXT and len(ops) >= 2:
            idx = u16(ops)
            if idx < n:
                text = clean_text(ss[idx])
                if text and not text.startswith(";"):
                    events.append({"kind": "message", "line": line,
                                   "speaker": speaker, "voice": voice,
                                   "text": text})
                    note(idx, "message")
            speaker = None
            voice = None
        elif op == OP_SELECT and len(ops) >= 2:
            idx = u16(ops)
            if idx >= n:
                continue
            target = None
            # 选项后面通常跟 0x06（选项序号），然后 0x1B（跳转目标）
            for j in range(i + 1, min(i + 4, len(ins))):
                if ins[j][1] == OP_JUMP:
                    t = u16(ins[j][2])
                    if t is not None and t < n:
                        target = clean_text(ss[t])
                        note(t, "choice_target")
                    break
            label = clean_text(ss[idx])
            note(idx, "choice")
            events.append({"kind": "choice", "line": line,
                           "label": label, "target": target})

    for idx, raw in enumerate(info["strings"]):
        kinds.setdefault(idx, "resource")
    return events, kinds


def group_choices(events):
    """事件里连续的 choice 归为同一组。"""
    groups = []
    cur = []
    for e in events:
        if e["kind"] == "choice":
            if not cur:
                groups.append(cur)
            cur.append(e)
        else:
            cur = []
    return groups


# ---------------------------------------------------------------- 导出
def render_file(info, events, kinds, outdir):
    lines = [f"# {info['name']}  (size={info['size']}, "
             f"strings={len(info['strings'])})", ""]
    lines.append("## 字符串池")
    for idx, raw in enumerate(info["strings"]):
        lines.append(f"{idx:4} [{kinds[idx]}] {clean_text(decode(raw))}")
    groups = [g for g in group_choices(events)]
    if groups:
        lines.append("")
        lines.append("## 选项组")
        for gi, g in enumerate(groups, 1):
            lines.append(f"组 {gi}:")
            for e in g:
                tail = f" → {e['target']}" if e["target"] else ""
                lines.append(f"  - {e['label']}{tail}")
    path = os.path.join(outdir, info["name"] + ".txt")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines))
    return path


def render_scenario(parsed, outdir, title, cfg):
    n_msg = sum(1 for _, ev, _ in parsed for e in ev if e["kind"] == "message")
    n_choice = sum(len(g) for _, ev, _ in parsed for g in group_choices(ev))

    md = []
    md.append(f"# {title}　DxLib MED 剧本汇总\n")
    md.append("> 格式：DxLib `MDE0` 脚本（Fudegaki 加密）"
              "　·　编码：CP932（Shift-JIS）")
    md.append(f"> 文件：**{len(parsed)}** 个　·　正文：**{n_msg}** 条"
              f"　·　选项：**{n_choice}** 个")
    md.append("> 正文/说话人/语音/选项均按字节码还原："
              "`0x01` 正文、`0x0D` 说话人、`0x14` 语音、"
              "`0x0A` 选项、`0x1B` 跳转。`[~…]` 注音已去掉。\n")

    md.append("## 文件索引\n")
    md.append("| 文件 | 字符串 | 正文 | 选项 | 标签 | 明细 |")
    md.append("|:--|--:|--:|--:|:--|:--|")
    for info, ev, kinds in parsed:
        n_text = sum(1 for e in ev if e["kind"] == "message")
        n_c = sum(len(g) for g in group_choices(ev))
        labels = "、".join(decode(x) for x in info["labels"]) or "—"
        md.append(f"| [{info['name']}](#{info['name']}) | {len(info['strings'])} "
                  f"| {n_text} | {n_c} | {labels} "
                  f"| [txt]({info['name']}.txt) |")
    md.append("")

    md.append("## 选项一览\n")
    md.append("| 文件 | 选项 | 跳转 |")
    md.append("|:--|:--|:--|")
    for info, ev, kinds in parsed:
        for g in group_choices(ev):
            for e in g:
                md.append(f"| {info['name']} | {e['label']} "
                          f"| {e['target'] or '—'} |")
    md.append("")

    md.append("---\n")
    md.append("## 正文\n")
    notes = cfg.get("notes", {})
    for info, events, kinds in parsed:
        md.append(f'<a id="{info["name"]}"></a>\n')
        md.append(f"### {info['name']}\n")
        note = notes.get(info["name"], "")
        sub = [f"{len(info['strings'])} 串", f"[明细]({info['name']}.txt)"]
        if note:
            sub.insert(0, note)
        md.append("　·　".join(sub) + "\n")

        groups = group_choices(events)
        gid_of = {}
        for gi, g in enumerate(groups):
            for e in g:
                gid_of[id(e)] = gi
        emitted = set()
        segments = []
        cur = []

        def flush():
            if cur:
                segments.append(("text", list(cur)))
                cur.clear()

        for e in events:
            if e["kind"] == "choice":
                gi = gid_of.get(id(e))
                if gi is None or gi in emitted:
                    continue
                emitted.add(gi)
                flush()
                segments.append(("choice", groups[gi]))
                continue
            text = e["text"]
            if e["speaker"]:
                text = f"{e['speaker']}：{text}"
            if text:
                cur.append(text)
        flush()

        if not segments:
            md.append("_（无正文）_\n")
        for kind, payload in segments:
            if kind == "text":
                md.append("```text")
                md.extend(payload)
                md.append("```\n")
            else:
                md.append("**【选择肢】**\n")
                for k, e in enumerate(payload, 1):
                    tail = f" → {e['target']}" if e["target"] else ""
                    md.append(f"{k}. {e['label']}{tail}")
                md.append("")

    path = os.path.join(outdir, "_scenario.md")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(md))
    return path


def render_tsv(parsed, outdir):
    path = os.path.join(outdir, "_strings.tsv")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("file\tindex\tkind\ttext\n")
        for info, ev, kinds in parsed:
            for idx, raw in enumerate(info["strings"]):
                text = clean_text(decode(raw)).replace("\t", "\\t")
                f.write(f"{info['name']}\t{idx}\t{kinds[idx]}\t{text}\n")
    return path


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="med.py", description="DxLib MED (MDE0/Fudegaki) 剧本解包器")
    ap.add_argument("src", nargs="?", default="original",
                    help="剧本目录（默认 ./original）")
    ap.add_argument("-o", "--out", default="_unpacked",
                    help="输出目录（默认 ./_unpacked）")
    ap.add_argument("-t", "--title", default=None,
                    help="汇总标题（默认取剧本目录的上一级目录名）")
    ap.add_argument("--config", default=None, help="游戏配置 json")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    key = cfg.get("key", "")
    key_b = key.encode("cp932") if isinstance(key, str) else bytes(key)
    if not key_b:
        ap.error("config 里没有 key")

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
            info = parse(path, key_b)
        except MedError as e:
            failures.append((name, str(e)))
            continue
        events, kinds = analyze(info)
        parsed.append((info, events, kinds))

    for info, events, kinds in parsed:
        render_file(info, events, kinds, args.out)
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
