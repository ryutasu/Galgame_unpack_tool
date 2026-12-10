"""產生代理 DLL 的匯出轉送表（MSVC 用）。

讀一個系統 DLL（例如 C:\\Windows\\SysWOW64\\winmm.dll）的匯出表，輸出一個 C 檔，
用 linker 指令把每個匯出原樣轉送給系統那一份，序號也保持一致：

    python gen_proxy.py C:\\Windows\\SysWOW64\\winmm.dll build\\proxy_winmm.c

轉送目標寫成 \\\\.\\GLOBALROOT\\SystemRoot\\SysWOW64\\<dll>：不會繞回遊戲資料夾裡的自己。
限制：只支援 64 位元 Windows（有 SysWOW64）；玩家端 Windows 10/11 皆為 64 位元版本居多。
"""
import struct
import sys
from pathlib import Path


def exports(data: bytes):
    """回傳 [(序號, 名稱或 None)]，略過空的項目。只解析 PE32（32 位元）。"""
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file")
    nsec, = struct.unpack_from("<H", data, pe + 6)
    optsize, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    if struct.unpack_from("<H", data, opt)[0] != 0x10B:
        raise ValueError("not a 32-bit DLL")
    exp_rva, = struct.unpack_from("<I", data, opt + 96)
    secs = [struct.unpack_from("<8xIIII", data, opt + optsize + 40 * i) for i in range(nsec)]

    def off(rva):
        for vsize, va, rsize, raw in secs:
            if va <= rva < va + max(vsize, rsize):
                return rva - va + raw
        raise ValueError(f"rva {rva:#x} outside sections")

    if not exp_rva:
        return []
    e = off(exp_rva)
    base, nfun, nname, afun, aname, aord = struct.unpack_from("<IIIIII", data, e + 16)
    names = {}
    for i in range(nname):
        n_rva, = struct.unpack_from("<I", data, off(aname) + 4 * i)
        idx, = struct.unpack_from("<H", data, off(aord) + 2 * i)
        s = off(n_rva)
        names[idx] = data[s:data.index(b"\0", s)].decode("ascii")
    out = []
    for i in range(nfun):
        if struct.unpack_from("<I", data, off(afun) + 4 * i)[0]:
            out.append((base + i, names.get(i)))
    return out


def render(dll_name: str, items) -> str:
    target = "\\\\\\\\.\\\\GLOBALROOT\\\\SystemRoot\\\\SysWOW64\\\\" + dll_name  # C 字串裡的 \\.\GLOBALROOT\...
    lines = [f"/* 由 gen_proxy.py 產生：{dll_name} 的 {len(items)} 個匯出全部轉送給系統那一份 */"]
    for ordinal, name in items:
        if name:
            lines.append(f'#pragma comment(linker, "/export:{name}={target}.{name},@{ordinal}")')
        else:
            lines.append(f'#pragma comment(linker, "/export:__galtl_ord{ordinal}={target}.#{ordinal},@{ordinal},NONAME")')
    return "\n".join(lines) + "\n"


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    src, dst = Path(argv[1]), Path(argv[2])
    items = exports(src.read_bytes())
    if not items:
        print(f"{src}: no exports", file=sys.stderr)
        return 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(render(src.name.lower(), items), encoding="utf-8")
    print(f"{src.name}: {len(items)} exports")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
