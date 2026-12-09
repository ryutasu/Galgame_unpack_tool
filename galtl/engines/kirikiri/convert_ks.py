#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把解密后的 .ks（UTF-16LE）转成 UTF-8，并抽出「说话人：台词」格式的纯文本。

用法:
    python convert_ks.py <明文目录> <文本输出目录> [--utf8 <UTF-8副本目录>]

文本约定:
    说话人：台词             有 [名前] 的对话
    旁白文字                 没有说话人的叙述
    【标题】                 场景标题（*main_010|xxx）
    【选项】 1. … 2. …       [射精選択] 这类选择点
    【分支：xxx】            选项对应的分支入口（*eja_a|xxx）
"""
import argparse
import os
import re
import sys

CHOICE_TAG = re.compile(r'^\[[^\]]*選択[^\]]*\]$')


def read_ks(path):
    raw = open(path, 'rb').read()
    if raw[:2] == b'\xff\xfe':
        t = raw.decode('utf-16-le')
    elif raw[:2] == b'\xfe\xff':
        t = raw.decode('utf-16-be')
    elif raw[:3] == b'\xef\xbb\xbf':
        t = raw[3:].decode('utf-8')
    else:
        try:                      # 已是 UTF-8 的明文
            t = raw.decode('utf-8')
        except UnicodeDecodeError:
            t = raw.decode('utf-16-le', errors='replace')
    return t.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')


def collect_choices(lines, stem):
    """带 | 的标签：与文件名同名的那个是场景标题，其余视为选项。"""
    opts = []
    for line in lines:
        m = re.match(r'^\*([^|\s]+)\|(.+)$', line.strip())
        if m and m.group(1) != stem:
            opts.append(m.group(2).strip())
    return opts


def extract_dialogue(text, stem):
    lines = text.splitlines()
    opts = collect_choices(lines, stem)
    out, cur, done_choice = [], '', False

    for line in lines:
        s = line.strip()
        if not s or s.startswith(';'):
            continue

        # 场景标题 / 选项分支入口
        m = re.match(r'^\*([^|\s]+)\|(.+)$', s)
        if m:
            if m.group(1) == stem:
                out.extend(('', '【%s】' % m.group(2).strip(), ''))
            else:
                out.extend(('', '【分支：%s】' % m.group(2).strip(), ''))
            cur = ''
            continue
        if s.startswith('*'):
            name = s.lstrip('*').split('|')[0]
            if name != 'prepare' and not name.startswith('scene_'):
                out.extend(('', '【%s】' % name, ''))
            cur = ''
            continue

        # 选择点
        if CHOICE_TAG.match(s) and opts and not done_choice:
            out.extend(('', '【选项】'))
            for i, o in enumerate(opts, 1):
                out.append('  %d. %s' % (i, o))
            out.append('')
            done_choice = True
            continue

        # 说话人
        m = re.match(r'^\[名前[^\]]*\]', s)
        if m:
            tag = m.group(0)
            mm = (re.search(r'id=【(.*?)】', tag)
                  or re.search(r'id=(\S+?)[\s\]]', tag + ' '))
            cur = mm.group(1) if mm else ''
            s = s[m.end():].strip()
            if not s:
                continue

        if s in ('[￥]', '[改ページ]'):
            cur = ''            # 换行/翻页后名字框清空，后续是无说话人的旁白
            continue

        had_open = False
        if s.startswith('['):
            tags = re.findall(r'\[[^\]]*\]', s)
            had_open = '[「]' in tags
            s = re.sub(r'^(?:\[[^\]]*\])+', '', s).strip()
            if not s:
                continue

        if had_open and s.endswith('」'):
            s = s[:-1]
        if not s:
            continue
        out.append('%s：%s' % (cur, s) if cur else s)

    return '\n'.join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('src', help='解密后的 UTF-16LE .ks 目录')
    ap.add_argument('dst_txt', help='「说话人：台词」纯文本输出目录')
    ap.add_argument('--utf8', metavar='DIR', help='另外写一份 UTF-8 .ks 副本到 DIR（可选）')
    a = ap.parse_args()

    os.makedirs(a.dst_txt, exist_ok=True)
    if a.utf8:
        os.makedirs(a.utf8, exist_ok=True)
    n = 0
    for f in sorted(os.listdir(a.src)):
        if not f.lower().endswith('.ks'):
            continue
        t = read_ks(os.path.join(a.src, f))
        if a.utf8:
            with open(os.path.join(a.utf8, f), 'w', encoding='utf-8', newline='\r\n') as fp:
                fp.write(t)
        with open(os.path.join(a.dst_txt, f[:-3] + '.txt'), 'w',
                  encoding='utf-8', newline='\r\n') as fp:
            fp.write(extract_dialogue(t, f[:-3]))
        n += 1
    print('converted', n)


if __name__ == '__main__':
    main()
