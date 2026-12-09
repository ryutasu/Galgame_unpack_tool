#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YU-RIS 引擎 .ybn 反编译封装。

外部依赖（不随本仓库分发，需自行获取）
--------------------------------------
    yuri 反编译器：https://github.com/shimamura-sakura/yuri
        本仓库不内置，推荐 clone 到仓库外，例如：
        E:\\Software\\galgame\\yuri

    运行环境：Python 3.13（3.12 / 3.14 都不行）+ 三个包：
        murmurhash2  xor_cipher  deflate

依赖位置（二选一，缺省读环境变量 YURI_HOME）：
    export YURI_HOME="E:/Software/galgame/yuri"
    # 或运行时传 --yuri E:/Software/galgame/yuri

用法：
    python decompile_yuris.py <ysbin目录> <输出目录> [--ver 479] [--key 0] [--yuri DIR]

--key 缺省表示用引擎默认值 0xD36FAC96；M.C.催眠研究 系列 的 ybn **未加密**，须传 --key 0
（判断方法：ystNNNNN.ybn 第 32 字节起若已是合理的命令流，即未加密）。

<ysbin目录> 需包含 ysc.ybn / ysv.ybn / ysl.ybn / yst_list.ybn 及 yst*.ybn，
可从游戏 pac/ysbin.ypf 整包解出（yuri 自带 ypf 读取）。

示例（uv 临时环境，不落 venv）：
    uv run --python 3.13 --with murmurhash2 --with xor_cipher --with deflate \
        python galtl/engines/yuris/decompile_yuris.py <ysbin> <out> --yuri E:/Software/galgame/yuri
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_YURI = os.environ.get("YURI_HOME", "")


def import_yuri(home):
    """校验并导入 yuri；所有第三方 import 都集中在这里。"""
    if not home:
        sys.exit("找不到 yuri：请设置环境变量 YURI_HOME，或用 --yuri 指定目录\n"
                 "  git clone https://github.com/shimamura-sakura/yuri E:/Software/galgame/yuri")
    if not os.path.isdir(home):
        sys.exit("yuri 目录不存在：%s\n"
                 "  git clone https://github.com/shimamura-sakura/yuri %s"
                 % (home, home))
    sys.path.insert(0, home)
    try:
        from yuri import yuridec
        from yuri.fileformat import YSCD
        from yuri.fileformat.common import Rdr, CP932
    except ImportError as e:
        sys.exit("导入 yuri 失败：%s\n"
                 "需要 Python 3.13 和 murmurhash2 / xor_cipher / deflate。\n"
                 "例如：uv run --python 3.13 --with murmurhash2 --with xor_cipher "
                 "--with deflate python ..." % e)
    return yuridec, YSCD, Rdr, CP932


def load_ycd(home, ver, YSCD, Rdr, CP932):
    """官方编译器里的系统变量名表，可选，能补出 @gInt1139 这类名字的语义。"""
    p = os.path.join(home, "YSCom", "%d.ycd" % ver)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "rb") as f:
            return YSCD.read(Rdr.from_bio(f, CP932))
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(
        prog="decompile_yuris.py",
        description="YU-RIS .ybn 反编译（调用外部 yuri）")
    ap.add_argument("iroot", help="ysbin 目录")
    ap.add_argument("oroot", help="输出目录")
    ap.add_argument("--ver", type=int, default=479, help="YSTB 版本（默认 479）")
    ap.add_argument("--key", type=lambda s: int(s, 0), default=None,
                    help="XOR 密钥；省略=引擎默认 0xD36FAC96，--key 0=未加密")
    ap.add_argument("--yuri", default=DEFAULT_YURI,
                    help="yuri 解压根目录（默认读环境变量 YURI_HOME）")
    args = ap.parse_args()

    yuridec, YSCD, Rdr, CP932 = import_yuri(args.yuri)

    if not os.path.isdir(args.iroot):
        sys.exit("找不到 ysbin 目录：%s" % args.iroot)

    yuridec.run(args.iroot, args.oroot, ienc="CP932", oenc="utf-8",
                yscd=load_ycd(args.yuri, args.ver, YSCD, Rdr, CP932),
                dcls=yuridec.YDecYuris,
                mp_parallel=False, also_dump=False,
                key=args.key,          # None = 引擎默认 0xD36FAC96
                ver=args.ver)
    print("done ->", args.oroot)


if __name__ == "__main__":
    main()
