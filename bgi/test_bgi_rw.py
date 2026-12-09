# -*- coding: utf-8 -*-
"""合成数据往返测试：python bgi/test_bgi_rw.py（尚未用真实游戏文件验证）"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bgi_arc  # noqa: E402
import bgi_bcs  # noqa: E402
import bgi_inject  # noqa: E402


def make_bcs():
    """main.bsb：带说话人台词 + 旁白 + 一条跳转（操作数是代码偏移，回写后必须不变）。"""
    strs = ["main.bsb", "【太郎】", "こんにちは。", "message", "静かな夜だった。"]
    pool, offs = b"", []
    code_len = 4 * 22
    for s in strs:
        offs.append(code_len + len(pool))
        pool += s.encode("cp932") + b"\x00"
    st, (fn, name, t1, msg, t2) = code_len, offs
    code = [0x7F, st, 1, 0x03, name, 0x03, t1, 0x03, msg,
            0x7F, st, 2, 0x03, t2, 0x03, msg,
            0x30, 0x04, 0x00, 3, 0xF9, 0xF4]  # 0x30 跳转到代码偏移 4；push_int 3
    assert len(code) * 4 == code_len
    hdr = struct.pack("<I", 4)
    return bgi_bcs.MAGIC + hdr + struct.pack(f"<{len(code)}I", *code) + pool


class Inject(unittest.TestCase):
    def setUp(self):
        self.data = make_bcs()
        self.ids = {t: o for o, t in bgi_inject.strings(self.data)}

    def test_identity(self):
        self.assertEqual(bgi_inject.inject(self.data, {}), self.data)

    def test_roundtrip(self):
        tr = {self.ids["【太郎】"]: "【太郎さま】",            # 变长
              self.ids["こんにちは。"]: "你好",                   # 变短，GBK
              self.ids["静かな夜だった。"]: "那是一个安静的夜晚。"}
        new = bgi_inject.inject(self.data, tr, encoding="gbk")
        old, info = bgi_bcs.parse(self.data), bgi_bcs.parse(new)
        # 代码区长度与非字符串操作数不变
        self.assertEqual(info["strtab"], old["strtab"])
        self.assertEqual([r[0] for r in info["refs"]], [r[0] for r in old["refs"]])
        self.assertEqual(new[old["strtab"] - 16:old["strtab"]], self.data[old["strtab"] - 16:old["strtab"]])
        pool = dict(info["pool"])
        got = [pool[s].decode("gbk") for _, s, _ in info["refs"]]
        self.assertEqual(got, ["【太郎さま】", "你好", "message", "那是一个安静的夜晚。", "message"])
        # 原解包器的台词还原在回写后的文件上照常工作
        self.assertEqual(len(bgi_bcs.script_of(info)), 3)

    def test_charmap(self):
        # 借字：简体「这」CP932 没有，映射成「這」
        new = bgi_inject.inject(self.data, {self.ids["こんにちは。"]: "这是"},
                                charmap=str.maketrans("这", "這"))
        self.assertIn("這是\0".encode("cp932"), new)

    def test_unencodable(self):
        with self.assertRaises(bgi_bcs.BcsError):
            bgi_inject.inject(self.data, {self.ids["こんにちは。"]: "这"})
        with self.assertRaises(bgi_bcs.BcsError):
            bgi_inject.inject(self.data, {12345: "x"})


class Arc(unittest.TestCase):
    def test_roundtrip(self):
        entries = [("main", make_bcs()), ("背景01", b"CompressedBG___\x00xx"), ("empty", b"")]
        for v1 in (False, True):
            blob = bgi_arc.write(entries, v1=v1)
            self.assertEqual(bgi_arc.read(blob), entries)
            self.assertEqual(bgi_arc.write(bgi_arc.read(blob), v1=v1), blob)
        self.assertEqual(bgi_arc.kind(entries[1][1]), "CompressedBG___")
        self.assertEqual(bgi_arc.kind(entries[0][1]), "raw")

    def test_bad(self):
        with self.assertRaises(bgi_arc.ArcError):
            bgi_arc.read(b"nope")
        with self.assertRaises(bgi_arc.ArcError):
            bgi_arc.write([("x" * 16, b"")], v1=True)


if __name__ == "__main__":
    unittest.main()
