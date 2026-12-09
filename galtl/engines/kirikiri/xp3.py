#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KiriKiri2 / KiriKiriZ 标准 XP3 封包读写（未加密）。仅用标准库。

格式（全部小端）
----------------
    magic       11 B  'XP3\\r\\n \\n\\x1a\\x8b\\x67\\x01'
    v2 头:      u64 0x17, u32 1, 然后在 0x17 处是一段「垫子」索引:
                u8 0x80(CONTINUE|RAW), u64 0, u64 真正的索引偏移
    v1 头:      u64 索引偏移
    索引头      u8 flag(低 3 位: 0=原样 1=zlib; 0x80=后面还有一段)
                zlib: u64 压缩长, u64 原长, 数据   原样: u64 长度, 数据
                （CONTINUE 段读完后紧跟 u64 下一段的偏移）
    索引内容    一串 chunk: 4 字节标签 + u64 长度 + 内容
      File      子 chunk:
        info    u32 flags(0x80000000=加密), u64 原长, u64 包内长, u16 名长, UTF-16LE 名
        segm    每段 28 B: u32 flags(0=原样 1=zlib), u64 偏移, u64 原长, u64 包内长
        adlr    u32 adler32（解压后整文件）
        time    u64 FILETIME（可选）
      其他标签（如 krkrz 的 hnfn/eliF 之类）原样保留，不解析。

往返一致性：未修改的文件直接搬运原始段字节；索引内容重新序列化后若与原索引相同，
连压缩后的索引字节也沿用原件，所以「解包不改再封包」与原包逐字节一致
（前提：原包的数据段按偏移连续排列、紧接在头部之后）。

用法
----
    python xp3.py list   <xxx.xp3>
    python xp3.py unpack <xxx.xp3> <输出目录>
    python xp3.py pack   <目录> <out.xp3> [--store]          # 新建封包（如 patch.xp3）
    python xp3.py repack <原.xp3> <替换目录> <out.xp3>       # 只替换目录里出现的文件
"""
import argparse
import os
import struct
import sys
import zlib

MAGIC = b'XP3\r\n \n\x1a\x8b\x67\x01'
ENC_MASK, ENC_RAW, ENC_ZLIB, CONTINUE = 0x07, 0, 1, 0x80
FLAG_ENCRYPTED = 0x80000000
CUSHION = 0x17


class Xp3Error(Exception):
    pass


class Entry:
    """一个包内文件。segments: [(flags, offset, size, packed_size)]，offset 指向原包。"""

    def __init__(self, name):
        self.name = name                 # 包内路径，'/' 分隔
        self.flags = 0
        self.size = 0
        self.packed = 0
        self.segments = []
        self.adler = 1
        self.time = None                 # bytes(8) 或 None
        self.chunks = []                 # [(tag, body)] 按原顺序，含 info/segm/adlr/time 占位

    @property
    def encrypted(self):
        return bool(self.flags & FLAG_ENCRYPTED)


def _chunks(buf):
    i = 0
    while i < len(buf):
        if i + 12 > len(buf):
            raise Xp3Error('index chunk truncated at %d' % i)
        tag = buf[i:i + 4]
        n, = struct.unpack_from('<Q', buf, i + 4)
        body = buf[i + 12:i + 12 + n]
        if len(body) != n:
            raise Xp3Error('chunk %r truncated' % tag)
        yield tag, body
        i += 12 + n


def _chunk(tag, body):
    return tag + struct.pack('<Q', len(body)) + body


class Archive:
    def __init__(self, path):
        self.path = path
        self.f = open(path, 'rb')
        head = self.f.read(len(MAGIC))
        if head != MAGIC:
            raise Xp3Error('not an XP3 file: %s' % path)
        ofs, = struct.unpack('<Q', self.f.read(8))
        self.v2 = ofs == CUSHION
        self.index_parts = []            # [(flag, raw_index_bytes, stored_bytes)]
        while True:
            self.f.seek(ofs)
            flag = self.f.read(1)[0]
            if flag & ENC_MASK == ENC_ZLIB:
                csize, rsize = struct.unpack('<QQ', self.f.read(16))
                stored = self.f.read(csize)
                raw = zlib.decompress(stored)
                if len(raw) != rsize:
                    raise Xp3Error('index size mismatch')
            elif flag & ENC_MASK == ENC_RAW:
                rsize, = struct.unpack('<Q', self.f.read(8))
                stored = raw = self.f.read(rsize)
            else:
                raise Xp3Error('unknown index encoding %#x' % flag)
            self.index_parts.append((flag, raw, stored))
            if not flag & CONTINUE:
                break
            ofs, = struct.unpack('<Q', self.f.read(8))
        self.index_offset = ofs
        self.entries, self.extra = [], []    # extra: 非 File 的顶层 chunk
        for tag, body in _chunks(b''.join(p[1] for p in self.index_parts)):
            if tag == b'File':
                self.entries.append(self._parse_file(body))
            else:
                self.extra.append((tag, body))

    @staticmethod
    def _parse_file(body):
        e = Entry(None)
        for tag, b in _chunks(body):
            if tag == b'info':
                e.flags, e.size, e.packed, nl = struct.unpack_from('<IQQH', b)
                e.name = b[22:22 + nl * 2].decode('utf-16-le')
            elif tag == b'segm':
                e.segments = [struct.unpack_from('<IQQQ', b, i) for i in range(0, len(b), 28)]
            elif tag == b'adlr':
                e.adler, = struct.unpack('<I', b[:4])
            elif tag == b'time':
                e.time = b
            e.chunks.append((tag, b))
        if e.name is None:
            raise Xp3Error('File chunk without info')
        return e

    def raw_segments(self, e):
        out = []
        for flags, ofs, size, psize in e.segments:
            self.f.seek(ofs)
            data = self.f.read(psize)
            if len(data) != psize:
                raise Xp3Error('%s: segment out of file' % e.name)
            out.append(data)
        return out

    def read(self, e, check=True):
        if e.encrypted:
            raise Xp3Error('%s: encrypted entry, needs a game-specific filter' % e.name)
        parts = []
        for (flags, _, size, _), data in zip(e.segments, self.raw_segments(e)):
            if flags & ENC_MASK == ENC_ZLIB:
                data = zlib.decompress(data)
            if len(data) != size:
                raise Xp3Error('%s: segment size mismatch' % e.name)
            parts.append(data)
        data = b''.join(parts)
        if check and zlib.adler32(data) != e.adler:
            raise Xp3Error('%s: adler32 mismatch' % e.name)
        return data

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _file_chunk(e, segments, adler, size, packed):
    name = e.name.encode('utf-16-le')
    info = struct.pack('<IQQH', e.flags, size, packed, len(name) // 2) + name
    segm = b''.join(struct.pack('<IQQQ', *s) for s in segments)
    fresh = {b'info': info, b'segm': segm, b'adlr': struct.pack('<I', adler)}
    order = e.chunks or [(b'info', b''), (b'segm', b''), (b'adlr', b'')] + (
        [(b'time', e.time)] if e.time else [])
    return _chunk(b'File', b''.join(_chunk(t, fresh.get(t, b)) for t, b in order))


def write(out_path, items, src=None, v2=True, extra=(), compress_level=9):
    """items: [(Entry, data)]。data 为 bytes 时重新压缩写入；为 None 时从 src 搬运原段。"""
    tmp = out_path + '.tmp'
    with open(tmp, 'wb') as w:
        w.write(MAGIC)
        if v2:
            w.write(struct.pack('<QI', CUSHION, 1) + bytes([CONTINUE | ENC_RAW]) + struct.pack('<Q', 0))
            ptr_pos = w.tell()
            w.write(b'\0' * 8)
        else:
            ptr_pos = len(MAGIC)
            w.write(b'\0' * 8)
        index = []
        for e, data in items:
            if data is None:
                segs = []
                for (flags, _, size, psize), raw in zip(e.segments, src.raw_segments(e)):
                    segs.append((flags, w.tell(), size, psize))
                    w.write(raw)
                adler, size, packed = e.adler, e.size, e.packed
            else:
                z = zlib.compress(data, compress_level) if compress_level else None
                use_z = z is not None and len(z) < len(data)
                stored = z if use_z else data
                segs = [(ENC_ZLIB if use_z else ENC_RAW, w.tell(), len(data), len(stored))]
                w.write(stored)
                adler, size, packed = zlib.adler32(data), len(data), len(stored)
            index.append(_file_chunk(e, segs, adler, size, packed))
        index += [_chunk(t, b) for t, b in extra]
        raw = b''.join(index)
        idx_ofs = w.tell()
        orig = src.index_parts if src else None
        if orig and len(orig) == 1 and orig[0][1] == raw:
            flag, _, stored = orig[0]       # 索引未变：沿用原压缩字节，保证逐字节一致
        else:
            flag, stored = ENC_ZLIB, zlib.compress(raw, 9)
        if flag & ENC_MASK == ENC_ZLIB:
            w.write(bytes([flag]) + struct.pack('<QQ', len(stored), len(raw)) + stored)
        else:
            w.write(bytes([flag]) + struct.pack('<Q', len(stored)) + stored)
        w.seek(ptr_pos)
        w.write(struct.pack('<Q', idx_ofs))
    os.replace(tmp, out_path)


def new_entry(name):
    e = Entry(name.replace('\\', '/'))
    return e


def repack(src_path, out_path, replace=None):
    """replace: {包内名: 新 bytes}。不在其中的文件原样搬运。"""
    replace = dict(replace or {})
    with Archive(src_path) as a:
        items = [(e, replace.pop(e.name, None)) for e in a.entries]
        items += [(new_entry(n), d) for n, d in sorted(replace.items())]
        write(out_path, items, src=a, v2=a.v2, extra=a.extra)


def pack_dir(src_dir, out_path, compress_level=9):
    items = []
    for root, _, files in os.walk(src_dir):
        for f in files:
            p = os.path.join(root, f)
            items.append((new_entry(os.path.relpath(p, src_dir)), open(p, 'rb').read()))
    items.sort(key=lambda it: it[0].name)
    write(out_path, items, compress_level=compress_level)


def _safe_join(root, name):
    p = os.path.normpath(os.path.join(root, name))
    if os.path.commonpath([os.path.abspath(root), os.path.abspath(p)]) != os.path.abspath(root):
        raise Xp3Error('unsafe path in archive: %r' % name)
    return p


def unpack(xp3_path, out_dir):
    n = skipped = 0
    with Archive(xp3_path) as a:
        for e in a.entries:
            if e.encrypted:
                print('skip encrypted:', e.name, file=sys.stderr)
                skipped += 1
                continue
            p = _safe_join(out_dir, e.name)
            os.makedirs(os.path.dirname(p) or '.', exist_ok=True)
            with open(p, 'wb') as fp:
                fp.write(a.read(e))
            n += 1
    return n, skipped


def _read_dir(d):
    out = {}
    for root, _, files in os.walk(d):
        for f in files:
            p = os.path.join(root, f)
            out[os.path.relpath(p, d).replace('\\', '/')] = open(p, 'rb').read()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list').add_argument('xp3')
    p = sub.add_parser('unpack'); p.add_argument('xp3'); p.add_argument('out')
    p = sub.add_parser('pack'); p.add_argument('dir'); p.add_argument('out')
    p.add_argument('--store', action='store_true', help='不压缩')
    p = sub.add_parser('repack'); p.add_argument('xp3'); p.add_argument('dir'); p.add_argument('out')
    a = ap.parse_args()
    if a.cmd == 'list':
        with Archive(a.xp3) as x:
            for e in x.entries:
                print('%10d %10d %s%s' % (e.size, e.packed, e.name, ' [enc]' if e.encrypted else ''))
    elif a.cmd == 'unpack':
        print('extracted %d, skipped %d encrypted' % unpack(a.xp3, a.out))
    elif a.cmd == 'pack':
        pack_dir(a.dir, a.out, 0 if a.store else 9)
    elif a.cmd == 'repack':
        repack(a.xp3, a.out, _read_dir(a.dir))


if __name__ == '__main__':
    main()
