#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KiriKiri2 加密 .ks 静态解密（针对 催眠日記 逆向的算法）。仅用标准库。

密文结构
--------
    [3 字节头  X, X, ~X] + 密文正文
    plain[i] = SBOX[cipher[i]] ^ key          # key 为每文件 1 字节常量

SBOX 是从 45 组「密文 + 运行时明文」反推出来的 256 字节置换表，与 ref_hist（明文
字节分布，用来猜 key）一起放在 **每作一份** 的 key json 里，通过 --key 显式传入：

    tool/kirikiri/key_saiminnikki.json

这两个表都由该作的样本推出（SBOX 依赖引擎/保护壳版本，ref_hist 依赖文本语言与用字），
换游戏不要直接复用，按下面的 --build 重推。

用法
----
    # 解密（未知 key 时靠明文分布猜，正确解的相似度会明显领先）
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
    names = [f for f in sorted(os.listdir(enc_dir))
             if os.path.exists(os.path.join(dec_dir, f))]
    if not names:
        sys.exit('没有成对文件')

    maps = {}
    for n in names:
        e = open(os.path.join(enc_dir, n), 'rb').read()[HEADER:]
        d = open(os.path.join(dec_dir, n), 'rb').read()
        maps[n] = byte_map(e, d)

    base_name = names[0]
    base = maps[base_name]
    votes = collections.defaultdict(collections.Counter)
    for k, v in base.items():
        votes[k][v] += 3                      # 基准帧加权

    deltas = {}
    for n in names[1:]:
        m = maps[n]
        shared = [k for k in m if k in base]
        if not shared:
            continue
        delta = collections.Counter(base[k] ^ m[k] for k in shared).most_common(1)[0][0]
        deltas[n] = delta
        for k, v in m.items():
            votes[k][v ^ delta] += 1

    sbox = {k: c.most_common(1)[0][0] for k, c in votes.items()}

    ref = collections.Counter()
    for n in names:
        ref.update(open(os.path.join(dec_dir, n), 'rb').read())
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


def guess_key(data, sbox, ref):
    counts = collections.Counter(data)
    best = (-1.0, 0)
    for k in range(256):
        h = {sbox[b] ^ k: n for b, n in counts.items()}
        s = similarity(h, ref)
        if s > best[0]:
            best = (s, k)
    return best[1], best[0]


def decrypt(enc_dir, out_dir, sbox, ref):
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for n in sorted(os.listdir(enc_dir)):
        if not n.lower().endswith('.ks'):
            continue
        data = open(os.path.join(enc_dir, n), 'rb').read()[HEADER:]
        k, sim = guess_key(data, sbox, ref)
        out = bytes(sbox[b] ^ k for b in data)
        if out[:1] == b'\xff':               # 表内少量错项会破坏 BOM，直接补回
            out = b'\xff\xfe' + out[2:]
        open(os.path.join(out_dir, n), 'wb').write(out)
        rows.append((n, k, sim))
    for n, k, sim in rows:
        print('%-22s key=%02x sim=%.3f' % (n, k, sim))
    print('decrypted', len(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--build', nargs=2, metavar=('ENC_DIR', 'PLAIN_DIR'),
                    help='从密文/明文对反推 SBOX')
    ap.add_argument('-o', '--out', help='--build 输出的 key json（必填）')
    ap.add_argument('--key', help='解密用的 key json（每作一份，放在 tool/kirikiri/）')
    ap.add_argument('enc_dir', nargs='?')
    ap.add_argument('out_dir', nargs='?')
    a = ap.parse_args()

    if a.build:
        if not a.out:
            ap.error('--build 需要 -o <输出 json>，例如 tool/kirikiri/key_saiminnikki.json')
        build_sbox(a.build[0], a.build[1], a.out)
        return
    if not a.enc_dir or not a.out_dir:
        ap.error('需要 <密文目录> <输出目录>，或用 --build')
    if not a.key:
        ap.error('需要 --key <key.json>；每作一份，放在 tool/kirikiri/，见 tool/kirikiri/README.md')
    sbox, ref = load_key(a.key)
    decrypt(a.enc_dir, a.out_dir, sbox, ref)


if __name__ == '__main__':
    main()
