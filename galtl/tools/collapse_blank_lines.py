#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
将文件里连续 2 个以上的空行压缩为 1 个空行。

编码：以 Shift-JIS（cp932，微软扩展版，是 Shift-JIS 的超集）读写。

用法示例：
    python collapse_blank_lines.py *.txt
    python collapse_blank_lines.py "data/*.log" "sub/*.dat" --dry-run
    python collapse_blank_lines.py a.txt b.txt "log/**/*.txt"
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys
import tempfile

ENCODING = "cp932"
ERRORS = "surrogateescape"   # 无法解码的原始字节原样保留，写回时还原


# ---------------------------------------------------------------------------
# 核心逻辑
# ---------------------------------------------------------------------------
def is_blank(line: str) -> bool:
    """去掉行尾换行符后，若该行只含空白字符则视为空行。"""
    return not line.strip()


def collapse(lines: list[str]) -> tuple[list[str], bool]:
    """把连续空行压缩为一个，返回 (新行列表, 是否有改动)。"""
    out: list[str] = []
    prev_blank = False
    for line in lines:
        blank = is_blank(line)
        if blank and prev_blank:
            continue                     # 连续空行：丢弃
        out.append(line)
        prev_blank = blank
    return out, out != lines


def rewrite_file(path: str, new_lines: list[str]) -> None:
    """用临时文件 + os.replace 原子地重写文件，保留原文件权限。"""
    dirname = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".collapse_", dir=dirname)
    try:
        # newline="" 让行尾（\n / \r\n / \r）原样写出
        with os.fdopen(fd, "w", encoding=ENCODING, errors=ERRORS, newline="") as f:
            f.writelines(new_lines)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def process_file(path: str, dry_run: bool) -> int:
    """处理单个文件，返回删除的空行数。"""
    with open(path, "r", encoding=ENCODING, errors=ERRORS, newline="") as f:
        lines = f.readlines()

    new_lines, changed = collapse(lines)
    if not changed:
        return 0

    removed = len(lines) - len(new_lines)
    if dry_run:
        print(f"[dry-run] {path}: 将删除 {removed} 个连续空行")
        return removed

    rewrite_file(path, new_lines)
    print(f"{path}: 已删除 {removed} 个连续空行")
    return removed


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------
def expand_patterns(patterns: list[str]) -> list[str]:
    """展开 glob 通配符，去重并保持顺序。"""
    files: list[str] = []
    for pat in patterns:
        if os.path.isfile(pat):
            matched = [pat]
        else:
            matched = [p for p in glob.glob(pat, recursive=True) if os.path.isfile(p)]
        if not matched:
            print(f"警告: 没有匹配到文件: {pat}", file=sys.stderr)
        files.extend(matched)

    result, seen = [], set()
    for f in files:
        if f not in seen:
            seen.add(f)
            result.append(f)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把文件中连续 2 个以上的空行压缩为 1 个（Shift-JIS 编码）。",
    )
    parser.add_argument(
        "patterns",
        nargs="+",
        metavar="FILE",
        help="文件路径或 glob 通配符，如 '*.txt'（含通配符时建议加引号）",
    )
    parser.add_argument(
        "-n", "--dry-run",
        action="store_true",
        help="只显示将要修改的内容，不写回文件",
    )
    args = parser.parse_args(argv)

    files = expand_patterns(args.patterns)
    if not files:
        print("没有找到任何文件。", file=sys.stderr)
        return 1

    total, failed = 0, 0
    for path in files:
        try:
            total += process_file(path, args.dry_run)
        except Exception as e:                       # noqa: BLE001
            failed += 1
            print(f"错误: {path}: {e}", file=sys.stderr)

    verb = "将删除" if args.dry_run else "共删除"
    msg = f"完成: {len(files) - failed} 个文件成功，{verb} {total} 个多余空行。"
    if failed:
        msg += f" 失败 {failed} 个。"
    print(msg)
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())