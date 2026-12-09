# -*- coding: utf-8 -*-
"""從遊戲自己的系統腳本（avgsystem 等）讀出立繪規則，並列出各函式的參數型別。

BurikoCompiledScript 代碼區是 dword 指令流；這裡只認得分析需要的指令，其餘當成無運算元：
    00 n 推整數  01 a 推跳躍目標  02 a 推區域變數位址  03 s 推字串  08 k 讀  09 k 寫  0a k 取參數
    19 k 條件跳  3f n  7f 池 行號（兩個運算元）  1c 依名呼叫  22 乘  95 字串比較  0x80 起是系統呼叫
函式開頭依序 `02 槽 0a 2` 取參數，第一個槽拿到最後一個參數。

標頭：u32 引用數 + 名稱… + u32 函式數 + (名稱\\0, u32 代碼偏移)…，代碼偏移相對代碼區。

立繪規則（stand_rule）以「字串比較 → 條件跳 → 跳過的區塊」為 if 的形狀，線性走一遍函式：
    if 參數 == "字"：區塊裡給某整數槽常數        → 位置表 {字: 位移}
                    給字串緩衝常數              → 對應表 map
    if 參數 == ""： 給緩衝/槽常數               → default；給非常數（讀存檔）→ keep
                    只呼叫系統函式（同一個多次）  → clear_if_empty，單次 → exit_if_empty
    連續的 0x91 串接                             → 檔名樣板，緩衝依上面追回是哪個參數
    串接結果餵給的系統呼叫裡、出現在位置表的槽     → x 位置參數
"""
import struct

from . import bgi_bcs

_OPERANDS = {0x00: 1, 0x01: 1, 0x02: 1, 0x03: 1, 0x08: 1, 0x09: 1, 0x0A: 1, 0x19: 1, 0x3F: 1, 0x7F: 2}
_CALL, _JC, _JMP, _MUL, _STORE, _STRCMP, _CONCAT = 0x1C, 0x19, 0x18, 0x22, 0x09, 0x95, 0x91


def _str(info, off):
    data, base = info["data"], info["base"]
    return bgi_bcs.decode(data[base + off:data.index(b"\0", base + off)])


def instructions(info):
    """[(代碼偏移, 指令, 運算元)]，偏移相對代碼區。"""
    data, base = info["data"], info["base"]
    w = struct.unpack_from(f"<{(info['strtab'] - base) // 4}I", data, base)
    out, i = [], 0
    while i < len(w):
        k = _OPERANDS.get(w[i], 0)
        out.append((i * 4, w[i], w[i + 1:i + 1 + k]))
        i += 1 + k
    return out


def functions(info):
    """{函式名: 代碼偏移}（標頭的函式表）。"""
    data, p = info["data"], 0x20
    try:
        n, p = struct.unpack_from("<I", data, p)[0], p + 4
        for _ in range(n):  # 引用的其他腳本名
            p = data.index(b"\0", p) + 1
        n, p, out = struct.unpack_from("<I", data, p)[0], p + 4, {}
        for _ in range(n):
            e = data.index(b"\0", p)
            out[bgi_bcs.decode(data[p:e])] = struct.unpack_from("<I", data, e + 1)[0]
            p = e + 5
        return out if p <= info["base"] else {}
    except (struct.error, ValueError):
        return {}


def call_sites(info):
    """[(函式名, [("s", 字串) | ("i", 整數), …])]：每個 `03 名 1c` 前連續推入的值（含更早的，用的人取尾端）。"""
    out, pushes = [], []
    ins = instructions(info)
    for k, (_, op, a) in enumerate(ins):
        if op == 0x7F:
            continue
        if op == 0x03 and k + 1 < len(ins) and ins[k + 1][1] == _CALL:
            out.append((_str(info, a[0]), pushes))
            pushes = []
        elif op == 0x03:
            pushes = pushes + [("s", _str(info, a[0]))]
        elif op == 0x00:
            pushes = pushes + [("i", a[0] - (1 << 32) if a[0] >> 31 else a[0])]
        elif op != _CALL:
            pushes = []
    return out


def body(info, name):
    """函式 name 的 (參數槽 → 參數序號, 指令串)；找不到回 None。"""
    funcs = functions(info)
    if name not in funcs:
        return None
    start = funcs[name]
    end = min([o for o in funcs.values() if o > start] + [info["strtab"] - info["base"]])
    ins = [x for x in instructions(info) if start <= x[0] < end and x[1] != 0x7F]
    slots = [ins[k - 1][2][0] for k, x in enumerate(ins) if x[1] == 0x0A and ins[k - 1][1] == 0x02]
    return {s: len(slots) - 1 - k for k, s in enumerate(slots)}, ins


def stand_rule(info, name, strpos):
    """立繪函式的規則，格式同 options.preview.stand；strpos 為 {參數序號: 第幾個字串參數}。讀不出檔名回 None。"""
    got = body(info, name)
    if not got:
        return None
    args, ins = got
    end = ins[-1][0]
    cond = cond_end = None
    stack, src, mapping, default, keep, ints = [], {}, {}, {}, set(), {}
    pieces, empty_calls, image_slots, name_buf = [], {}, set(), None
    for off, op, a in ins:
        if cond_end is not None and off >= cond_end:
            cond = cond_end = None
        lit, k = cond or (None, None)
        if op == 0x00:
            stack.append(("i", a[0] - (1 << 32) if a[0] >> 31 else a[0]))
        elif op == 0x01:
            stack.append(("to", a[0]))
        elif op == 0x02:
            stack.append(("addr", a[0]))
        elif op == 0x03:
            stack.append(("s", _str(info, a[0])))
        elif op == 0x08 and stack and stack[-1][0] == "addr":
            stack[-1] = ("val", stack[-1][1])
        elif op == _MUL and len(stack) >= 2 and stack[-1][0] == stack[-2][0] == "i":
            stack[-2:] = [("i", stack[-2][1] * stack[-1][1])]
        elif op == _STRCMP:
            s = [t[1] for t in stack if t[0] == "s"]
            v = [args[t[1]] for t in stack if t[0] == "val" and t[1] in args]
            cmp_ = (s[0], v[0]) if len(s) == 1 and len(v) == 1 else None
            stack = []
        elif op == _JC:
            target = [t[1] for t in stack if t[0] == "to"]
            if cmp_ and target and cond is None:
                cond, cond_end = cmp_, target[0]
            stack = []
        elif op == _JMP:
            target = [t[1] for t in stack if t[0] == "to"]
            if cond and lit == "" and target and target[0] >= end - 16 and k not in keep and k not in default:
                empty_calls.setdefault(k, 0)  # 空白就直接結束函式：退場
            stack = []
        elif op in (_STORE, 0x48, 0x90, _CONCAT, 0x98) or op >= 0x80:
            dst = [t[1] for t in stack if t[0] == "addr" and t[1] not in args]
            vals = [t for t in stack if t[0] != "addr" or t[1] in args]
            if op == _CONCAT and dst:
                p = stack[0]
                pieces.append(("arg", args[p[1]]) if p[0] == "val" and p[1] in args else
                              ("s", p[1]) if p[0] == "s" else ("buf", p[1]))
                name_buf = dst[-1]
            elif op >= 0x80 and op != 0x98:
                if cond and lit == "" and not dst:
                    empty_calls[k] = empty_calls.get(k, 0) + 1
                if name_buf is not None and ("addr", name_buf) in stack:  # 吃檔名的系統呼叫
                    image_slots = {t[1] for t in stack if t[0] == "val"}
                    break
            if dst and op != _CONCAT:
                d = dst[0]
                const = vals[-1][1] if vals and vals[-1][0] in ("s", "i") and op != 0x98 else None
                if cond and lit:
                    if const is not None:
                        mapping.setdefault(d, (k, {}))[1][lit] = const
                elif cond and lit == "":
                    if const is not None:
                        default[k] = str(const)
                    else:
                        keep.add(k)
                    src.setdefault(d, k)
                elif vals and vals[0][0] == "val" and vals[0][1] in args and op != _STORE:
                    src[d] = args[vals[0][1]]
            stack = []
        elif op != 0x7F:
            stack = []
    if not pieces:
        return None
    fmt = []
    for kind, v in pieces:
        if kind == "s":
            fmt.append(v.replace("{", "{{").replace("}", "}}"))
        else:
            a = v if kind == "arg" else src.get(v, mapping.get(v, (None,))[0])
            if a not in strpos:
                return None
            fmt.append("{%d}" % strpos[a])
    rule = {"cmd": name, "args": len(strpos), "key": strpos[pieces[0][1]] if pieces[0][0] == "arg" else 0,
            "name": "".join(fmt)}
    clears = [k for k, n in empty_calls.items() if n > 1 and k in strpos]
    exits = [k for k, n in empty_calls.items() if n <= 1 and k in strpos]
    if exits:
        rule["exit_if_empty"] = strpos[exits[0]]
    if clears:
        rule["clear_if_empty"] = strpos[clears[0]]
    smap = {str(strpos[k]): m for d, (k, m) in mapping.items() if k in strpos and all(isinstance(x, str) for x in m.values())}
    if smap:
        rule["map"] = smap
    for k in keep:  # 沿用值存在整數存檔區（讀回時轉字串），從沒設過就是 "0"
        default.setdefault(k, "0")
    if default:
        rule["default"] = {str(strpos[k]): v for k, v in default.items() if k in strpos}
    if keep:
        rule["keep"] = sorted(strpos[k] for k in keep if k in strpos)
    xs = [(d, k, m) for d, (k, m) in mapping.items()
          if d in image_slots and k in strpos and all(isinstance(x, int) for x in m.values())]
    if xs:
        rule["x"] = {"arg": strpos[xs[0][1]], "offsets": xs[0][2]}
    return rule


def syscalls(info, name):
    """函式裡各系統呼叫出現的次數 {指令: 次數}。"""
    got = body(info, name)
    out = {}
    for _, op, _ in (got[1] if got else ()):
        if op >= 0x80:
            out[op] = out.get(op, 0) + 1
    return out


def stand_release(info, rule):
    """立繪函式「全部退場」區塊用的系統呼叫（之後拿來找清立繪的函式）；找不到回 None。"""
    _, ins = body(info, rule["cmd"])
    for i, (off, op, a) in enumerate(ins):
        if op == _JC and i >= 2 and ins[i - 1][1] == 0x01:
            target = ins[i - 1][2][0]
            ops = [o for x, o, _ in ins[i + 1:] if x < target and o >= 0x80]
            if len(ops) > 1 and len(set(ops)) == 1:
                return ops[0]
    return None
