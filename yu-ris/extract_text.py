#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 yuri 反编译出的 .yst 里抽「说话人：台词」格式的纯文本，并保留选项与选项去向。

用法:
    python extract_text.py <yst剧本目录> <文本输出目录> [--no-target]

文本约定:
    说话人：台词      原文是 名前「台词」的形式
    旁白文字          没有说话人的叙述
    【选项】          ES.SEL.SET 里的 PSTR/PSTR2/…
      1. 文本  → #MC1_01_1 ⇢ gouryuu01（本文件）
                      选项去向：→ 显式跳转，⇢ 顺序落入，/ 条件分叉

选项去向是怎么来的
------------------
E-ris 的选项是三段式，都写在同一个 yst 里：

    GOSUB[#="ES.SEL.GO"  PSTR="MC1_01_1" PSTR2="MC1_01_2" …]      ← 每个选项的跳转标签
    GOSUB[#="ES.SEL.SET" PSTR="１：近づく" PSTR2="２：動かない" …]   ← 显示文本
    … WAIT … GO[#=$gStr1086]                                       ← 按选择结果跳

把同一次选择里的 GO 表与 SET 表按下标对齐，就得到「第 n 个选项 → 标签」。之后：

  * 标签不在本文件        → 它就是别的剧本（文件）名，直接写文件名
  * 标签在本文件          → 标成本文件标签，顺着该段往下找第一个 GO / 顺序落入，最多 4 跳
  * 段里有多个 GO（按 flag 条件跳）→ 同目录的剧本优先，其次才列引擎脚本

`--no-target` 可关掉箭头部分，回到老格式。
"""
import os
import re
import sys
from dataclasses import dataclass, field

CMD = re.compile(r'^[A-Z][A-Z0-9_]*\[')
JP = re.compile(r'[\u3040-\u30ff\u4e00-\u9fff]')
SPEECH = re.compile(r'^([^\s「」、。！？…]{1,12})「(.+)」$')
PSTR = re.compile(r'PSTR(\d*)=(?:"([^"]*)"|\'([^\']*)\')')
GO = re.compile(r'GO\[#="([^"]+)"\]')
LABEL = re.compile(r'#=\s*([^\s;"]+)')

MAXHOP = 4


def labels_in(line):
    """一行里的所有标签。同一行可能写多个，如 `#=SCENARIO_START;#=SCENARIO_LOGO`。"""
    s = line.strip()
    return LABEL.findall(s) if s.startswith('#') else []


@dataclass
class Ctx:
    labels: dict = field(default_factory=dict)   # 文件名 → {标签: 行号}
    entry: dict = field(default_factory=dict)    # 标签 → 文件名（含引擎脚本）
    engine: set = field(default_factory=set)     # 来自上一层目录的引擎脚本标签
    files: dict = field(default_factory=dict)    # 文件名 → 行列表
    files: dict = field(default_factory=dict)    # 文件名 → 行列表


def parse_options(seg):
    """从 ES.SEL.SET 的 GOSUB 里按 PSTR/PSTR2/… 顺序取非空项。"""
    opts = []
    for m in PSTR.finditer(seg):
        idx = int(m.group(1)) if m.group(1) else 1
        text = m.group(2) if m.group(2) is not None else m.group(3)
        if text and text.strip():
            opts.append((idx, text.strip()))
    opts.sort()
    return [t for _, t in opts]


def build_ctx(src):
    """读入目录内所有 .txt，建立标签表；上一层目录只用来补引擎脚本的标签。"""
    ctx, files = Ctx(), {}
    for f in sorted(os.listdir(src)):
        if f.endswith('.txt'):
            with open(os.path.join(src, f), encoding='utf-8', errors='replace') as fp:
                files[f] = fp.read().splitlines()
    for fn, lines in files.items():
        tb = {}
        for i, line in enumerate(lines):
            for lab in labels_in(line):
                tb.setdefault(lab, i)
                ctx.entry.setdefault(lab, fn)
        ctx.labels[fn] = tb

    ctx.files = files
    ctx.files = files
    parent = os.path.dirname(os.path.abspath(src))
    if os.path.isdir(parent):
        for f in sorted(os.listdir(parent)):
            if not f.endswith('.txt') or f in files:
                continue
            with open(os.path.join(parent, f), encoding='utf-8', errors='replace') as fp:
                for line in fp:
                    for lab in labels_in(line):
                        if lab not in ctx.entry:
                            ctx.entry[lab] = f
                            ctx.engine.add(lab)
    return files, ctx


def block_info(lines, start):
    """看 start 行所在标签段：返回 (GO 目标表, 下一个标签, 段内是否有选项)。

    YST 的标签不阻断执行，段末没有 GO 时会顺序落入下一个标签，这种「顺序落入」
    和显式跳转等价，所以一并记下来。
    """
    gotos, next_label, has_choice = [], None, False
    for line in lines[start + 1:]:
        s = line.strip()
        labs = labels_in(s)
        if labs:
            next_label = labs[0]
            break
        if 'ES.SEL.SET' in s:
            has_choice = True
        for t in GO.findall(line):
            if t not in gotos:
                gotos.append(t)
    return gotos, next_label, has_choice


def resolve(ctx, fn, target):
    """把选项目标解析成人能看的一句话。"""
    home = ctx.labels[fn]
    if target not in home:
        dst = ctx.entry.get(target)
        if dst is None:                       # 大小写不同也认一下
            low = target.lower()
            dst = next((f for f in ctx.entry.values() if f[:-4].lower() == low), None)
        return '%s.txt' % dst[:-4] if dst else '%s（未找到同名剧本）' % target

    # chain 里每项是 (箭头, 文本)：'→' 显式 GO，'⇢' 顺序落入，'·' 备注
    chain, cur, seen = [], target, {target}
    for _ in range(MAXHOP):
        gotos, nxt_label, has_choice = block_info(ctx.files[fn], ctx.labels[fn][cur])
        gotos = [t for t in gotos if t != cur]

        # 落到剧本文件的跳转优先；同目录剧本 > 引擎脚本 > 本文件标签
        files = [t for t in gotos if t not in ctx.labels[fn] and t in ctx.entry]
        native = [t for t in files if t not in ctx.engine]
        if native:
            files = native
        if len(files) > 1:
            return '#%s → %s' % (target, ' / '.join('%s.txt' % ctx.entry[t][:-4] for t in files))
        if files:
            chain.append(('→', '%s.txt' % ctx.entry[files[0]][:-4]))
            break
        if len(gotos) > 1:                    # 多个本地标签/未知目标，全列
            head = ' '.join('%s %s' % c for c in chain)
            return ('#%s %s ' % (target, head) if head else '#%s ' % target) + ' / '.join(gotos)
        if gotos:
            t = gotos[0]
            chain.append(('→', t))
            if t in ctx.labels[fn] and t not in seen:
                seen.add(t)
                cur = t
                continue
            return '#%s %s' % (target, ' '.join('%s %s' % c for c in chain))
        if has_choice:                        # 段末又进了一次选择
            chain.append(('·', '又一处【选项】'))
            break
        if nxt_label and nxt_label in ctx.labels[fn] and nxt_label not in seen:
            seen.add(nxt_label)
            chain.append(('⇢', nxt_label))
            cur = nxt_label
            continue
        chain.append(('·', '剧本结束'))
        break

    if not chain:
        return '#%s（本文件，段内无跳转）' % target
    tail = ' '.join('%s %s' % c for c in chain)
    # 链尾还停在本文件标签上才加后缀；已经落到别的剧本文件就不加
    last = chain[-1][1]
    return '#%s %s%s' % (target, tail, '（本文件）' if last in ctx.labels[fn] else '')


def extract(fn, lines, ctx, want_target=True):
    out, pending = [], None
    for line in lines:
        s = line.strip()
        if not s:
            continue
        labs = labels_in(s)
        if labs:
            out.extend(('', '【%s】' % ' / '.join(labs), ''))
            continue

        if 'ES.SEL.GO' in s:
            pending = parse_options(s)      # GO 表与 SET 表同构，复用同一个解析
            continue

        # 选项：整行可能混着多条语句，只在含 ES.SEL.SET 时单独处理
        if 'ES.SEL.SET' in s:
            for seg in s.split(';'):
                if 'ES.SEL.SET' in seg:
                    opts = parse_options(seg)
                    if opts:
                        out.extend(('', '【选项】'))
                        for i, o in enumerate(opts, 1):
                            tip = ''
                            if want_target and pending and i <= len(pending):
                                tip = '  → ' + resolve(ctx, fn, pending[i - 1])
                            out.append('  %d. %s%s' % (i, o, tip))
                        out.append('')
                        pending = None
            continue

        for seg in s.split(';'):
            seg = seg.strip()
            if not seg or '[' in seg or seg.startswith(('@', '$', '//')):
                continue
            if CMD.match(seg):
                continue
            if not JP.search(seg):
                continue
            m = SPEECH.match(seg)
            out.append('%s：%s' % (m.group(1), m.group(2)) if m else seg)
    return '\n'.join(out)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    src, dst = sys.argv[1], sys.argv[2]
    want_target = '--no-target' not in sys.argv
    files, ctx = build_ctx(src)
    os.makedirs(dst, exist_ok=True)
    for f, lines in files.items():
        with open(os.path.join(dst, f), 'w', encoding='utf-8', newline='\r\n') as fp:
            fp.write(extract(f, lines, ctx, want_target))
    print('extracted', len(files))


if __name__ == '__main__':
    main()
