"""產生代理 DLL 的匯出轉送表（MSVC 用）。

讀一個系統 DLL（例如 C:\\Windows\\SysWOW64\\winmm.dll）的匯出表，輸出一個 C 檔，
每個匯出是一個跳板，啟動時（galtl_proxy_init）從系統資料夾載入真正的 DLL 取得位址，序號保持一致：

    python gen_proxy.py C:\\Windows\\SysWOW64\\winmm.dll build\\proxy_winmm.c

系統 DLL 用完整路徑載入，不會繞回遊戲資料夾裡的自己；32 與 64 位元 Windows 都可用。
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
    """每個匯出一個小跳板：jmp 到啟動時從系統資料夾那一份取得的位址。

    執行時用 GetSystemDirectoryW 找系統 DLL（32 位元程式在 64 位元 Windows 上會被導到 SysWOW64，
    32 位元 Windows 則是 System32），不用 GLOBALROOT 轉送字串。跳板只用 MSVC x86 的 naked 函式。"""
    n = len(items)
    names = ", ".join(f'"{name}"' if name else "0" for _, name in items)
    ords = ", ".join(str(o) for o, _ in items)
    lines = [
        f"/* 由 gen_proxy.py 產生：{dll_name} 的 {n} 個匯出，轉給系統資料夾的同名 DLL */",
        "#include <windows.h>",
        f"static FARPROC g_fn[{n}];",
        f"static const char *const g_name[{n}] = {{{names}}};",
        f"static const WORD g_ord[{n}] = {{{ords}}};",
        "",
        "void galtl_proxy_init(void)",
        "{",
        "    WCHAR p[MAX_PATH + 32];",
        "    HMODULE m;",
        "    int i;",
        "    UINT len = GetSystemDirectoryW(p, MAX_PATH);",
        "    if (!len || len >= MAX_PATH) return;",
        f'    lstrcatW(p, L"\\\\{dll_name}");',
        "    m = LoadLibraryW(p);",
        "    if (!m) return;",
        f"    for (i = 0; i < {n}; i++)",
        "        g_fn[i] = GetProcAddress(m, g_name[i] ? g_name[i] : (LPCSTR)(ULONG_PTR)g_ord[i]);",
        "}",
        "",
    ]
    for i, (ordinal, name) in enumerate(items):
        lines.append(f"__declspec(naked) void galtl_e{i}(void) {{ __asm jmp dword ptr [g_fn + {4 * i}] }}")
        if name:
            lines.append(f'#pragma comment(linker, "/export:{name}=_galtl_e{i},@{ordinal}")')
        else:
            lines.append(f'#pragma comment(linker, "/export:__galtl_ord{ordinal}=_galtl_e{i},@{ordinal},NONAME")')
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
