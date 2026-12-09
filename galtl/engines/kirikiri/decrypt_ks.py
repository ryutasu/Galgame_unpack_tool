#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KiriKiri2 加密脚本静态解密（`.ks` / `.tjs`）。仅用标准库。

密文结构
--------
    [3 字节头  X, X, ~X] + 密文正文
    plain[i] = SBOX[cipher[i]] ^ key          # key 为每文件 1 字节常量

key 怎么来
----------
1. 本作所有脚本都以 UTF-16LE BOM 开头，正文前两个字节能解出 `FF FD/FE` 时，
   直接反推 `key = SBOX[cipher[0]] ^ 0xFF`。SBOX 里个别错项会把 `FE` 解成 `FD`，
   写回时补正即可。
2. 没有 BOM 时退回按明文分布猜：`.ks` 用 `ref_hist`，`.tjs` 用 UTF-16 代码文本打分。

SBOX 与 ref_hist 放在 **每作一份** 的 key json 里，通过 `--key` 显式传入：

    galtl/engines/kirikiri/key_saiminnikki.json

这两个表都由该作的样本推出（SBOX 依赖引擎/保护壳版本，ref_hist 依赖文本语言与用字），
换游戏不要直接复用，按下面的 `--build` 重推。

用法
----
    # 解密（递归输入目录、保持相对路径；只处理 .ks / .tjs）
    python decrypt_ks.py <密文目录> <输出目录> --key <key.json>

    # 反推 SBOX（需要成对的已知明文，例如 KrkrDump 的产物）
    python decrypt_ks.py --build <密文目录> <明文目录> -o <key.json>
"""
import argparse
import collections
import json
import os
import sys

HEADER = 3
SUPPORTED_EXT = ('.ks', '.tjs')
CODE_WORDS = ('function', 'var ', 'this.', '//', '/*', 'if(', 'else', 'class',
              'return', 'null', 'void', 'int ', 'string')


def load_key(path):
    d = json.load(open(path, encoding='utf-8'))
    sbox = {int(k): v for k, v in d['sbox'].items()}
    ref = {int(k): v for k, v in d['ref_hist'].items()}
    return sbox, ref


def byte_map(cipher, plain):
    """单文件的 密文字节 -> 明文字节 众数表。"""
    m = collections.defaultdict(collections.Counter)
    for a, b in zip(cipher, plain):
        m[a][b] += 1
    return {k: v.most_common(1)[0][0] for k, v in m.items()}


def build_sbox(enc_dir, dec_dir, out_path):
    """以第一组为基准坐标系，其余用常量 XOR 对齐后投票合并。"""
    pairs = []
    for dirpath, _, names in os.walk(enc_dir):
        for n in sorted(names):
            if not n.lower().endswith(SUPPORTED_EXT):
                continue
            src = os.path.join(dirpath, n)
            rel = os.path.relpath(src, enc_dir)
            dst = os.path.join(dec_dir, rel)
            if not os.path.exists(dst):          # 明文 dump 可能是平铺的
                dst = os.path.join(dec_dir, n)
            if os.path.exists(dst):
                pairs.append((rel, src, dst))
    pairs.sort()
    if not pairs:
        sys.exit('没有成对文件')

    maps = {}
    for rel, src, dst in pairs:
        e = open(src, 'rb').read()[HEADER:]
        d = open(dst, 'rb').read()
        maps[rel] = byte_map(e, d)

    base_name = pairs[0][0]
    base = maps[base_name]
    votes = collections.defaultdict(collections.Counter)
    for k, v in base.items():
        votes[k][v] += 3                      # 基准帧加权

    deltas = {}
    for rel, _, _ in pairs[1:]:
        m = maps[rel]
        shared = [k for k in m if k in base]
        if not shared:
            continue
        delta = collections.Counter(base[k] ^ m[k] for k in shared).most_common(1)[0][0]
        deltas[rel] = delta
        for k, v in m.items():
            votes[k][v ^ delta] += 1

    sbox = {k: c.most_common(1)[0][0] for k, c in votes.items()}

    # ref_hist 只拿 .ks 的明文统计，避免代码文本把对话用字分布带偏
    ref_pairs = [p for p in pairs if p[0].lower().endswith('.ks')] or pairs
    ref = collections.Counter()
    for _, _, dst in ref_pairs:
        ref.update(open(dst, 'rb').read())
    total = sum(ref.values())

    json.dump({'note': 'plain = sbox[cipher] ^ key；本表与具体作品绑定，不要跨作复用',
               'sbox': {str(k): v for k, v in sbox.items()},
               'ref_hist': {str(k): round(v / total, 6) for k, v in ref.items()}},
              open(out_path, 'w', encoding='utf-8'), indent=1)
    print('sbox entries', len(sbox), '->', out_path)
    print('deltas:', ', '.join('%s=%02x' % (n, d) for n, d in list(deltas.items())[:8]), '...')


def similarity(hist, ref):
    total = sum(hist.values())
    return sum(min(hist.get(k, 0) / total, ref.get(k, 0.0)) for k in range(256))


def bom_key(data, sbox):
    """正文以 UTF-16LE BOM 开头时，用首字节直接定出 key。"""
    if len(data) < 2:
        return None
    k = sbox[data[0]] ^ 0xFF
    if (sbox[data[1]] ^ k) in (0xFD, 0xFE):
        return k
    return None


def text_score(text):
    """UTF-16 代码/脚本文本的合理性打分（用于 .tjs 无 BOM 时猜 key）。"""
    if not text:
        return -1e9
    n = len(text)
    bad = text.count('\ufffd')
    ascii_ok = sum(1 for c in text if c in '\r\n\t' or ' ' <= c <= '~')
    jp = sum(1 for c in text if '\u3040' <= c <= '\u30ff' or '\u4e00' <= c <= '\u9fff'
             or '\uff00' <= c <= '\uffef')
    ctrl = sum(1 for c in text if ord(c) < 32 and c not in '\r\n\t')
    low = text.lower()
    kw = sum(low.count(w) for w in CODE_WORDS)
    return (ascii_ok + jp * 0.5 - bad * 4 - ctrl * 2) / n + kw * 0.05


def guess_key_hist(data, sbox, ref):
    counts = collections.Counter(data)
    best = (-1.0, 0)
    for k in range(256):
        h = {sbox[b] ^ k: n for b, n in counts.items()}
        s = similarity(h, ref)
        if s > best[0]:
            best = (s, k)
    return best[1], best[0]


def guess_key_text(data, sbox):
    best = (-1e9, 0)
    for k in range(256):
        out = bytes(sbox[b] ^ k for b in data)
        s = text_score(out.decode('utf-16le', 'replace'))
        if s > best[0]:
            best = (s, k)
    return best[1], best[0]


def pick_key(data, sbox, ref, ext):
    k = bom_key(data, sbox)
    if k is not None:
        return k, 1.0, 'bom'
    if ext == '.tjs':
        k, s = guess_key_text(data, sbox)
        return k, s, 'text'
    k, s = guess_key_hist(data, sbox, ref)
    return k, s, 'hist'


def decrypt(enc_dir, out_dir, sbox, ref):
    os.makedirs(out_dir, exist_ok=True)
    out_abs = os.path.abspath(out_dir)
    rows = []
    for dirpath, dirnames, names in os.walk(enc_dir):
        dirnames[:] = [d for d in dirnames
                       if os.path.abspath(os.path.join(dirpath, d)) != out_abs]
        for n in sorted(names):
            ext = os.path.splitext(n)[1].lower()
            if ext not in SUPPORTED_EXT:
                continue
            src = os.path.join(dirpath, n)
            rel = os.path.relpath(src, enc_dir)
            raw = open(src, 'rb').read()
            if len(raw) < HEADER + 2:
                print('skip (too short):', rel)
                continue
            header, data = raw[:HEADER], raw[HEADER:]
            if header[0] != header[1] or header[2] != (header[0] ^ 0xFF):
                print('skip (bad header):', rel)
                continue
            k, score, how = pick_key(data, sbox, ref, ext)
            out = bytes(sbox[b] ^ k for b in data)
            if out[:2] == b'\xff\xfd':       # 表内少量错项会破坏 BOM，直接补回
                out = b'\xff\xfe' + out[2:]
            elif out[:2] != b'\xff\xfe':
                print('warn (no BOM):', rel)
            dst = os.path.join(out_dir, rel)
            parent = os.path.dirname(dst)
            if parent:
                os.makedirs(parent, exist_ok=True)
            open(dst, 'wb').write(out)
            rows.append((rel, k, score, how))
    for rel, k, score, how in sorted(rows):
        print('%-48s key=%02x %-4s %.3f' % (rel, k, how, score))
    print('decrypted', len(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--build', nargs=2, metavar=('ENC_DIR', 'PLAIN_DIR'),
                    help='从密文/明文对反推 SBOX')
    ap.add_argument('-o', '--out', help='--build 输出的 key json（必填）')
    ap.add_argument('--key', help='解密用的 key json（每作一份，放在 galtl/engines/kirikiri/）')
    ap.add_argument('enc_dir', nargs='?')
    ap.add_argument('out_dir', nargs='?')
    a = ap.parse_args()

    if a.build:
        if not a.out:
            ap.error('--build 需要 -o <输出 json>，例如 galtl/engines/kirikiri/key_saiminnikki.json')
        build_sbox(a.build[0], a.build[1], a.out)
        return
    if not a.enc_dir or not a.out_dir:
        ap.error('需要 <密文目录> <输出目录>，或用 --build')
    if not a.key:
        ap.error('需要 --key <key.json>；每作一份，放在 galtl/engines/kirikiri/，见 galtl/engines/kirikiri/README.md')
    sbox, ref = load_key(a.key)
    decrypt(a.enc_dir, a.out_dir, sbox, ref)


if __name__ == '__main__':
    main()
