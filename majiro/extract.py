# -*- coding: utf-8 -*-
"""
Majiro .mjo 剧本提取器

用法:
    python extract.py [scenario目录] [输出目录] --config config_<slug>.json [--json]

产出:
    script/        剧情章节的阅读版（txt，含场景/音乐切换标记）
    script/_scenario.md  汇总：目录 + 每章全文（阅读用这份，与单章正文同层）
    asm/           全部 .mjo 的反汇编（含偏移、标签、字符串）
    json/          仅 --json 时生成：每条台词的偏移/源码行/说话人
"""
import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mjo_lib
from mjo_lib import Mjo, decode

# ---- 游戏相关数据全部来自外部配置（见 config_3tsunosaimin.json）----
CONFIG = {"game": "", "chapters": [], "fn_roles": {}}


def load_config(path):
    """读取本作配置：章节顺序/标题、syscall 哈希语义。

    缺省时按目录里的 .mjo 文件顺序处理、标题即文件名，不影响正文抽取，
    只是没有章节标题与〔背景/BGM〕这类标记。
    """
    if not path:
        return
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    CONFIG["game"] = cfg.get("game", "")
    chapters = []
    for c in cfg.get("chapters", []):
        if isinstance(c, str):
            chapters.append((c, c))
        else:
            chapters.append((c["file"], c.get("title") or c["file"]))
    CONFIG["chapters"] = chapters
    CONFIG["fn_roles"] = {int(k, 16): v for k, v in cfg.get("functions", {}).items()}


def discover_chapters(src):
    """没有配置时的兜底：按文件名排。"""
    return [(os.path.basename(p)[:-4], os.path.basename(p)[:-4])
            for p in sorted(glob.glob(os.path.join(src, "*.mjo")))]


TEXTCTL_NAME = {
    0x66: 'textctl66', 0x6e: '换行', 0x6f: 'textctl6f', 0x70: 'pause',
    0x72: 'textctl72', 0x73: 'textctl73', 0x77: 'cls',
}


def sim_args(ins):
    """按栈语义，为每条 call/syscall 补出参数列表（按压栈顺序）。返回 {索引: [args]}"""
    resolved = {}
    stack = []
    for i, (off, op, k, *r) in enumerate(ins):
        if k == 'pushstr':
            stack.append(r[0].decode('cp932', 'replace'))
        elif k in ('push', 'pushcopy', 'pushfloat', 'syscallpush', 'op80f'):
            stack.append(r[0] if r else None)
        elif k in ('call', 'syscall'):
            n = r[2] if k == 'call' else r[1]
            n = max(0, min(n, len(stack)))
            args = list(stack[len(stack) - n:]) if n else []
            if n:
                del stack[len(stack) - n:]
            resolved[i] = args
        else:
            stack = []
    return resolved


def fmt_str(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def fmt_args(args):
    """按 mjdisasm 的习惯：栈顶（最后压入）为第一个参数。"""
    parts = []
    for a in reversed(args):
        if isinstance(a, str):
            parts.append(fmt_str(a))
        elif a is None:
            parts.append('?')
        elif isinstance(a, bytes):
            parts.append(a.hex())
        else:
            parts.append(str(a))
    return ', '.join(parts)


def render_asm(m, ins, args_map, name):
    labels = {}
    n = 0
    for off, op, k, *r in ins:
        if k == 'jmp':
            t = off + 6 + r[0]
            labels.setdefault(t, 'L%d' % (len(labels) + 1))

    entries = {o: h for h, o in m.entrypoints}
    out = []
    out.append('; ==========================================================================')
    out.append('; %s  (Majiro bytecode)' % name)
    out.append('; 数据长度 %d 字节, 源码行 %d, 入口点 %d' % (m.datalen, m.lines, len(m.entrypoints)))
    for h, o in m.entrypoints:
        out.append(';   入口 0x%06X  $%08X%s' % (o, h, '   <- 主入口' if o == m.primary else ''))
    out.append('; ==========================================================================')
    out.append('')

    for i, (off, op, k, *r) in enumerate(ins):
        if off in labels:
            out.append('')
            out.append('@%s:' % labels[off])
        if off in entries:
            out.append('')
            out.append('# entrypoint $%08X%s' % (entries[off], '   ; 主入口' if off == m.primary else ''))
        elif i == 0:
            out.append('# entrypoint $%08X' % (m.entrypoints[0][0] if m.entrypoints else 0))

        prefix = '  %06X  ' % off
        if k == 'text':
            line = 'text      ' + fmt_str(r[0].decode('cp932', 'replace'))
        elif k == 'pushstr':
            line = 'pushstr   ' + fmt_str(r[0].decode('cp932', 'replace'))
        elif k == 'push':
            line = 'push      ' + str(r[0])
        elif k == 'pushcopy':
            line = 'pushcopy  ' + r[0].hex()
        elif k == 'pushfloat':
            line = 'pushfloat ' + r[0].hex()
        elif k == 'op80f':
            line = 'op80f     ' + r[0].hex()
        elif k == 'call':
            line = 'call      $%08X(%s)' % (r[0], fmt_args(args_map.get(i, [])))
        elif k == 'syscall':
            line = 'syscall   $%08X(%s)' % (r[0], fmt_args(args_map.get(i, [])))
        elif k == 'syscallpush':
            line = 'syspush   $%08X' % r[0]
        elif k == 'line':
            line = 'line      %d' % r[0]
        elif k == 'txtctl':
            line = 'textctl   %s' % TEXTCTL_NAME.get(r[0], '0x%02x' % r[0])
        elif k == 'jmp':
            t = off + 6 + r[0]
            line = 'jmp       @%s     ; 0x%06X' % (labels.get(t, '???'), t)
        elif k == 'switch':
            line = 'switch    ' + ', '.join('0x%06X' % (off + 4 + x) for x in r[0])
        elif k in ('op836', 'op829'):
            line = '%-9s %s' % (k, r[0].hex() if r[0] else '')
        elif k == 'exit':
            line = 'exit'
        elif k == 'processstr':
            line = 'textend'
        elif k == 'pop':
            line = 'pop'
        elif k == 'setstack0':
            line = 'setstack0'
        elif k == 'int2float':
            line = 'int2float'
        elif k.startswith('varop'):
            line = '%-9s %s' % (k, r[0].hex())
        elif k.startswith('noop'):
            line = k
        else:
            line = '%-9s %s' % (k, ', '.join(map(str, r)))
        out.append((prefix + line).rstrip())
    return '\n'.join(out)


def extract(path):
    m = Mjo(path)
    ins = decode(m.code)
    args_map = sim_args(ins)

    events = []
    speaker = None

    for i, (off, op, k, *r) in enumerate(ins):
        nxt = ins[i + 1][2] if i + 1 < len(ins) else None

        if k == 'text':
            s = r[0].decode('cp932', 'replace')
            if nxt == 'line' and s.startswith('【') and s.endswith('】'):
                speaker = s[1:-1]
            else:
                events.append(('msg', off, (speaker, s)))
                speaker = None
        elif k in ('call', 'syscall'):
            a = args_map.get(i, [])
            strs = [x for x in a if isinstance(x, str)]
            role = CONFIG["fn_roles"].get(r[0])
            if role == "image" and strs:
                v = strs[0]
                if v in ('black', 'white'):
                    tag, v = '画面', ('黑' if v == 'black' else '白')
                elif v.startswith('bg'):
                    tag = '背景'
                else:
                    tag = 'CG'
                events.append(('mark', off, (tag, v)))
            elif role == "bgm" and strs:
                events.append(('mark', off, ('BGM', strs[0])))
            elif role == "bgm_stop":
                events.append(('mark', off, ('BGM', '停止')))
            elif role == "script" and strs:
                events.append(('mark', off, ('跳转', strs[0])))
            elif role == "chapter" and len(a) >= 2 and strs:
                events.append(('mark', off, ('场景', '%s #%s' % (strs[0], a[0]))))
    return m, ins, args_map, events


def split_scenes(events, with_marks=True):
    """把事件流切成 [(场景标题, [条目...])]，条目为 ('msg', 说话人, 文本) 或 ('mark', 文本)。
    没有台词的场景（连续切背景）会并入下一场。"""
    scenes = []
    cur_title = None
    cur_items = []
    carry = []
    pending = []
    last_mark = None
    last_bg = None
    scene_no = 0

    def flush():
        nonlocal cur_items, cur_title, carry, scene_no
        if cur_title is None and not cur_items:
            return
        if not any(x[0] == 'msg' for x in cur_items):
            carry.extend(cur_items)
            cur_items = []
            cur_title = None
            return
        scene_no += 1
        title = ('场景 %d · %s' % (scene_no, cur_title)) if cur_title else ('场景 %d' % scene_no)
        scenes.append((title, carry + cur_items))
        carry = []
        cur_items = []
        cur_title = None

    for kind, off, payload in events:
        if kind == 'mark':
            tag, val = payload
            if tag == '场景':
                continue
            if not with_marks:
                if tag in ('背景', '画面') and last_bg != val:
                    last_bg = val
                    flush()
                    cur_title = val
                continue
            if last_mark == (tag, val):
                continue
            last_mark = (tag, val)
            if tag in ('背景', '画面'):
                flush()
                cur_title = val
            else:
                pending.append(('mark', '〔%s：%s〕' % (tag, val)))
        else:
            if pending:
                cur_items.extend(pending)
                pending = []
            last_mark = None
            sp, text = payload
            cur_items.append(('msg', sp, text))
    if pending:
        cur_items.extend(pending)
    flush()
    return scenes


def render_txt(title, m, name, scenes, with_marks):
    head = title if title == name else '%s　—　%s.mjo' % (title, name)
    lines = ['─' * 60, head,
             '格式：角色：「台词」　（无角色名的行＝旁白）', '', '─' * 60, '']
    for st, items in scenes:
        if with_marks and st:
            lines.append('【%s】' % st)
            lines.append('')
        for item in items:
            if item[0] == 'mark':
                lines.append(item[1])
            else:
                _, sp, text = item
                lines.append('%s：%s' % (sp, text) if sp else text)
        if with_marks:
            lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def md_lines_for_scene(scene_title, items, out):
    if scene_title:
        out.append('### ' + scene_title)
        out.append('')
    for item in items:
        if item[0] == 'mark':
            out.append('> ' + item[1])
            out.append('')
        else:
            _, sp, text = item
            if sp:
                out.append('**%s**：%s  ' % (sp, text))
            else:
                out.append(text + '  ')


def write_summary(outdir, chapters, total, game=""):
    """汇总版：目录 + 每章全文，写到单章正文所在的目录。"""
    head = ['# %s　剧本汇总' % (game or '剧本'), '',
            '由 `scenario/*.mjo`（Majiro 引擎字节码）提取。共 **%d 章 / %d 段台词**。'
            % (len(chapters), total),
            '',
            '> 格式：`**角色**：台词`（粗体为说话人），无角色名的行是旁白 / 内心独白。',
            '> `〔背景〕〔CG〕〔BGM〕〔画面〕` 为场景切换标记。',
            '', '---', '', '## 目录', '']
    for i, c in enumerate(chapters):
        tail = '' if c['title'] == c['anchor'] else '　`%s`' % c['anchor']
        head.append('- [%s](#ch-%02d)%s · %d 段' % (c['title'], i, tail, c['msgs']))
    head += ['', '---', '']

    body = []
    for i, c in enumerate(chapters):
        body.append('<a id="ch-%02d"></a>' % i)
        body.append('')
        body.append('## ' + c['title'])
        body.append('')
        meta = '台词 %d 段 · 源码行 %d' % (c['msgs'], c['lines'])
        if c['title'] != c['anchor']:
            meta = '`%s.mjo` · ' % c['anchor'] + meta
        body.append(meta)
        body.append('')
        for st, items in c['scenes']:
            md_lines_for_scene(st, items, body)
            body.append('')
        body.append('---')
        body.append('')

    with open(os.path.join(outdir, '_scenario.md'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(head + body).rstrip() + '\n')


def main():
    ap = argparse.ArgumentParser(description="Majiro .mjo 剧本提取")
    ap.add_argument("src", nargs="?", default="../scenario", help="scenario 目录")
    ap.add_argument("dst", nargs="?", default="../out", help="输出目录")
    ap.add_argument("--config", help="本作配置 json（章节顺序、syscall 哈希语义）")
    ap.add_argument("--json", action="store_true",
                    help="额外导出结构化 json（给二次开发用，日常阅读不需要）")
    args = ap.parse_args()

    src, dst = args.src, args.dst
    load_config(args.config)
    chapters = CONFIG["chapters"] or discover_chapters(src)

    sdir = os.path.join(dst, 'script')
    adir = os.path.join(dst, 'asm')
    jdir = os.path.join(dst, 'json')
    for d in (sdir, adir):
        os.makedirs(d, exist_ok=True)
    if args.json:
        os.makedirs(jdir, exist_ok=True)

    # 1) 全量反汇编：不区分剧情/系统，按原文件名平铺
    cache = {}
    for path in sorted(glob.glob(os.path.join(src, "*.mjo"))):
        base = os.path.basename(path)[:-4]
        m, ins, args_map, events = extract(path)
        cache[base] = (m, ins, args_map, events)
        with open(os.path.join(adir, base + '.asm.txt'), 'w',
                  encoding='utf-8', newline='\n') as f:
            f.write(render_asm(m, ins, args_map, base) + '\n')
    print('反汇编 %d 个 .mjo -> %s' % (len(cache), os.path.abspath(adir)))

    # 2) 剧情：单章阅读版 + 汇总（只有这里才需要区分剧情/系统）
    out_chapters = []
    total = 0
    for idx, (base, title) in enumerate(chapters):
        if base not in cache:
            print('跳过（不存在）:', os.path.join(src, base + '.mjo'))
            continue
        m, ins, args_map, events = cache[base]

        scenes_mark = split_scenes(events, True)
        msgs = [e for e in events if e[0] == 'msg']

        with open(os.path.join(sdir, '%02d_%s.txt' % (idx, base)), 'w',
                  encoding='utf-8', newline='\n') as f:
            f.write(render_txt(title, m, base, scenes_mark, True))

        if args.json:
            lines = []
            for kind, off, payload in events:
                if kind == 'mark':
                    tag, val = payload
                    lines.append({'offset': off, 'annotation': {tag: val}})
                else:
                    sp, tx = payload
                    lines.append({'offset': off, 'speaker': sp, 'text': tx})
            data = {
                'file': base + '.mjo',
                'source_lines': m.lines,
                'datalen': m.datalen,
                'entrypoints': [{'hash': '%08x' % h, 'offset': o, 'primary': o == m.primary}
                                for h, o in m.entrypoints],
                'lines': lines,
            }
            with open(os.path.join(jdir, base + '.json'), 'w',
                      encoding='utf-8', newline='\n') as f:
                json.dump(data, f, ensure_ascii=False, indent=1)

        out_chapters.append({'title': title, 'anchor': base, 'scenes': scenes_mark,
                             'msgs': len(msgs), 'lines': m.lines})
        total += len(msgs)
        print('%-10s 台词 %4d 段  场景 %2d  源码行 %4d'
              % (base, len(msgs), len(scenes_mark), m.lines))

    # 汇总和单章正文放同一层，跟 bgi / topcat 的做法一致
    write_summary(sdir, out_chapters, total, CONFIG["game"])
    print('\n合计 %d 段台词，输出目录：%s' % (total, os.path.abspath(dst)))


if __name__ == '__main__':
    main()
