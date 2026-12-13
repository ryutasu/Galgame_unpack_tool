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
GAP_LIMIT = 1 << 20     # 段与段之间最多搬运这么多原包字节


class Xp3Error(Exception):
    pass


# 加密條目（info flags 0x80000000）的解密濾鏡。吉里吉里由遊戲的 .tpm 外掛提供，常見作法是
# 以 adlr（明文 adler32）推出 1 位元組金鑰後整檔 XOR。這裡把金鑰公式參數化：
#     key = ((((adler >> shift) & 0xff) + add) & 0xff) ^ (0xff if inv else 0)
# 例：催眠日記本編 shift=3；特典CD 為 ~(x ^ ((adler & 0xff) + 1))，即 shift=0, add=1, inv=True。
# adler32 正好是驗證：解出來的 adler 對得上才算猜中，所以可以自動偵測、不用寫死。
# 另有整包固定 1 位元組的寫法 {'const': k}；操心術+ 的條目標了加密旗標但內容是明文，即 const 0。
def filter_key(filt, adler):
    if 'const' in filt:
        return filt['const']
    return ((((adler >> filt['shift']) & 0xff) + filt['add']) & 0xff) ^ (0xff if filt['inv'] else 0)


def apply_filter(filt, data, adler):
    k = filter_key(filt, adler)
    return data.translate(bytes(b ^ k for b in range(256)))


FILTER_CANDIDATES = [{'shift': s, 'add': a, 'inv': i}
                     for s in range(25) for a in (0, 1) for i in (False, True)] + [{'const': k} for k in range(256)]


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
        seen = set()
        while True:
            if ofs in seen:              # 續段指回讀過的位置：壞檔，不擋會無窮迴圈
                raise Xp3Error('index continuation loop')
            seen.add(ofs)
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

    def read(self, e, check=True, filt=None):
        if e.encrypted and filt is None:
            raise Xp3Error('%s: encrypted entry, needs a game-specific filter' % e.name)
        data = self._unpacked(e)
        if e.encrypted:
            data = apply_filter(filt, data, e.adler)
        if check and zlib.adler32(data) != e.adler:
            raise Xp3Error('%s: adler32 mismatch' % e.name)
        return data

    def _unpacked(self, e):
        """解壓後、未解密的內容。"""
        parts = []
        for (flags, _, size, _), data in zip(e.segments, self.raw_segments(e)):
            if flags & ENC_MASK == ENC_ZLIB:
                data = zlib.decompress(data)
            if len(data) != size:
                raise Xp3Error('%s: segment size mismatch' % e.name)
            parts.append(data)
        return b''.join(parts)

    def detect_filter(self, samples=6):
        """對最小的幾個加密條目試所有候選公式，adler32 全部對上的就是。沒有加密條目回傳 None；猜不到丟錯。"""
        enc = sorted((e for e in self.entries if e.encrypted and e.size), key=lambda e: e.size)[:samples]
        if not enc:
            return None
        raw = [self._unpacked(e) for e in enc]
        for f in FILTER_CANDIDATES:
            if all(zlib.adler32(apply_filter(f, d, e.adler)) == e.adler for d, e in zip(raw, enc)):
                return f
        raise Xp3Error('加密條目的濾鏡不在已知公式內，需要分析該作的 .tpm')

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


def write(out_path, items, src=None, v2=True, extra=(), compress_level=9, filt=None):
    """items: [(Entry, data)]。data 为 bytes 时重新压缩写入；为 None 时从 src 搬运原段。
    filt 不为 None 时，新写入的条目标为加密并用该滤镜加密（游戏的 tpm 读取时会解回来）。"""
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
        # 有原包时，把原包整个数据区（头部之后到最后一段结尾）原样搬过来：段可能共用、重叠、乱序，
        # 中间还有防解包警示图，整块搬最保险，原样重封因此逐字节一致。
        # shortcut: 被替换条目的旧数据仍留在数据区（多占空间），要瘦身时再改成按段搬运
        delta = 0
        if src is not None and src.entries:
            start = CUSHION + 17 if src.v2 else len(MAGIC) + 8
            end = max((o + p for e in src.entries for _, o, _, p in e.segments), default=start)
            if 0 <= src.index_offset - end <= GAP_LIMIT:
                end = src.index_offset
            delta = w.tell() - start
            src.f.seek(start)
            left = end - start
            while left > 0:
                chunk = src.f.read(min(left, 1 << 24))
                if not chunk:
                    raise Xp3Error('原包数据区被截断')
                w.write(chunk)
                left -= len(chunk)
        index = []
        for e, data in items:
            if data is None:
                segs = [(flags, ofs + delta, size, psize) for flags, ofs, size, psize in e.segments]
                adler, size, packed = e.adler, e.size, e.packed
            else:
                adler = zlib.adler32(data)
                if filt is not None:
                    e.flags |= FLAG_ENCRYPTED
                    data = apply_filter(filt, data, adler)
                elif e.encrypted:
                    raise Xp3Error('%s: 加密條目需要 filt' % e.name)
                z = zlib.compress(data, compress_level) if compress_level else None
                use_z = z is not None and len(z) < len(data)
                stored = z if use_z else data
                segs = [(ENC_ZLIB if use_z else ENC_RAW, w.tell(), len(data), len(stored))]
                w.write(stored)
                size, packed = len(data), len(stored)
            index.append(_file_chunk(e, segs, adler, size, packed))
        index += [_chunk(t, b) for t, b in extra]
        raw = b''.join(index)
        idx_ofs = w.tell()
        orig = [p for p in src.index_parts if p[1]] if src else None   # v2 的垫子是空的 RAW 段，略过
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


def pack_dir(src_dir, out_path, compress_level=9, filt=None):
    items = []
    for root, _, files in os.walk(src_dir):
        for f in files:
            p = os.path.join(root, f)
            items.append((new_entry(os.path.relpath(p, src_dir)), open(p, 'rb').read()))
    items.sort(key=lambda it: it[0].name)
    write(out_path, items, compress_level=compress_level, filt=filt)


def _safe_join(root, name):
    p = os.path.normpath(os.path.join(root, name))
    if os.path.commonpath([os.path.abspath(root), os.path.abspath(p)]) != os.path.abspath(root):
        raise Xp3Error('unsafe path in archive: %r' % name)
    return p


def unpack(xp3_path, out_dir):
    n = skipped = 0
    with Archive(xp3_path) as a:
        try:
            filt = a.detect_filter()
        except Xp3Error as err:
            print(err, file=sys.stderr)
            filt = None
        for e in a.entries:
            if e.encrypted and filt is None:
                print('skip encrypted:', e.name, file=sys.stderr)
                skipped += 1
                continue
            p = _safe_join(out_dir, e.name)
            os.makedirs(os.path.dirname(p) or '.', exist_ok=True)
            with open(p, 'wb') as fp:
                fp.write(a.read(e, filt=filt))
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
