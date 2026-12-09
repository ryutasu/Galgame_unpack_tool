"""BGI / Ethornell 引擎外掛：.arc → BurikoCompiledScript → 條目 → 回寫 → 散檔或 .arc。

work_dir 佈局：
    orig/<腳本名>      解出的原始腳本（extract / inject 永遠以它為準，所以 id 穩定）
    scripts/<腳本名>   注入譯文後的腳本
    bgi.json           每個腳本來自哪個 .arc（repack 為 arc 模式時用）

options：
    encoding  譯文編碼，預設 "cp932"（見 README「中文顯示」）
    charmap   {"简": "簡", ...} 借字表，編碼前替換
    repack    "loose"（預設，輸出散檔，放進遊戲根目錄即生效）或 "arc"（重建 .arc）
"""
from __future__ import annotations

import json
from pathlib import Path

from ...engine import Engine, register
from ...project import Entry
from . import bgi_arc, bgi_bcs, bgi_inject


def _is_bcs(body: bytes) -> bool:
    return body.startswith(bgi_bcs.MAGIC)


@register
class BgiEngine(Engine):
    name = "bgi"
    title = "BGI / Ethornell"

    @classmethod
    def detect(cls, game_dir):
        game_dir = Path(game_dir)
        for f in game_dir.glob("*.arc"):
            with open(f, "rb") as fh:
                if fh.read(12) in (bgi_arc.V1[0], bgi_arc.V2[0]):
                    return 0.9
        return 0.0

    def unpack(self, game_dir, work_dir):
        game_dir, work_dir = Path(game_dir), Path(work_dir)
        orig = work_dir / "orig"
        orig.mkdir(parents=True, exist_ok=True)
        src, packed = {}, 0
        for arc in sorted(game_dir.glob("*.arc")):
            data = arc.read_bytes()
            if not data.startswith((bgi_arc.V1[0], bgi_arc.V2[0])):
                continue
            for name, body in bgi_arc.read(data):
                if _is_bcs(body):
                    (orig / name).write_bytes(body)
                    src[name] = arc.name
                elif bgi_arc.kind(body) == "DSC FORMAT 1.00":
                    packed += 1
        # 遊戲根目錄裡的散檔優先於 .arc（引擎本身也是這樣讀）
        for f in game_dir.iterdir():
            if f.is_file() and f.suffix == "" and _is_bcs(f.open("rb").read(28)):
                (orig / f.name).write_bytes(f.read_bytes())
                src[f.name] = ""
        (work_dir / "bgi.json").write_text(
            json.dumps({"game_dir": str(game_dir), "source": src}, ensure_ascii=False, indent=1), encoding="utf-8")
        if not src:
            # shortcut: DSC FORMAT 1.00 解壓還沒實作，拿到真實樣本後補；先用 GARbro 解出腳本放進遊戲根目錄
            raise bgi_arc.ArcError(
                "找不到未壓縮的 BurikoCompiledScript；腳本可能是 DSC 壓縮，"
                f"請先用 GARbro 解出放到遊戲根目錄再試（DSC 壓縮條目 {packed} 個）")

    def _scripts(self, work_dir):
        return sorted((Path(work_dir) / "orig").iterdir())

    def extract(self, work_dir):
        out = []
        for f in self._scripts(work_dir):
            info = bgi_bcs.parse(f.read_bytes())
            pool, refs = dict(info["pool"]), info["refs"]
            kinds = {o: bgi_bcs.classify(r) for o, r in pool.items()}
            role, speaker = {}, {}
            for i, (_, soff, _) in enumerate(refs):
                if kinds[soff] != "text":
                    continue
                nxt = [refs[j][1] for j in (i + 1, i + 2) if j < len(refs)]
                cmd = [bgi_bcs.decode(pool[s]) for s in nxt]
                if len(nxt) == 2 and kinds[nxt[0]] == "text" and cmd[1] == "message":
                    role.setdefault(soff, "name")
                    speaker.setdefault(nxt[0], bgi_bcs.decode(pool[soff]))
                elif cmd[:1] == ["message"]:
                    role[soff] = "dialogue"
            seen = set()
            for _, soff, _ in refs:  # 依第一次被引用的順序 = 遊戲內順序
                if kinds[soff] != "text" or soff in seen:
                    continue
                seen.add(soff)
                r = role.get(soff, "other")
                out.append(Entry(
                    f"{f.name}#{soff:x}", bgi_bcs.decode(pool[soff]),
                    speaker=speaker.get(soff, "") if r == "dialogue" else "",
                    scene=f.name, meta={"offset": soff, "role": r},
                    note="" if r != "other" else "非台詞（選項/UI/參數），確認用途再譯"))
        return out

    def inject(self, work_dir, entries):
        work_dir = Path(work_dir)
        (work_dir / "scripts").mkdir(exist_ok=True)
        tr: dict[str, dict[int, str]] = {}
        for e in entries:
            if e.target:
                tr.setdefault(e.scene, {})[e.meta["offset"]] = e.target
        charmap = str.maketrans(self.options["charmap"]) if self.options.get("charmap") else None
        for f in self._scripts(work_dir):
            new = bgi_inject.inject(f.read_bytes(), tr.get(f.name, {}),
                                    self.options.get("encoding", "cp932"), charmap)
            (work_dir / "scripts" / f.name).write_bytes(new)

    def repack(self, work_dir, out_dir):
        work_dir, out_dir = Path(work_dir), Path(out_dir)
        changed = {f.name: f.read_bytes() for f in (work_dir / "scripts").iterdir()
                   if f.read_bytes() != (work_dir / "orig" / f.name).read_bytes()}
        if self.options.get("repack", "loose") == "loose":
            for name, body in changed.items():
                (out_dir / name).write_bytes(body)
            return
        info = json.loads((work_dir / "bgi.json").read_text(encoding="utf-8"))
        game_dir = Path(info["game_dir"])
        for arc in sorted({info["source"][n] for n in changed if info["source"].get(n)}):
            data = (game_dir / arc).read_bytes()
            entries = [(n, changed.get(n, b)) for n, b in bgi_arc.read(data)]
            (out_dir / arc).write_bytes(bgi_arc.write(entries, v1=data.startswith(bgi_arc.V1[0])))
        for n in changed:  # 本來就是散檔的照舊輸出散檔
            if not info["source"].get(n):
                (out_dir / n).write_bytes(changed[n])

    def verify(self, work_dir):
        problems = []
        for f in self._scripts(work_dir):
            data = f.read_bytes()
            try:
                if bgi_inject.inject(data, {}) != data:
                    problems.append(f"{f.name}: 空譯文回寫後與原檔不一致")
                new = Path(work_dir) / "scripts" / f.name
                if new.exists():
                    a, b = bgi_bcs.parse(data), bgi_bcs.parse(new.read_bytes())
                    if [r[0] for r in a["refs"]] != [r[0] for r in b["refs"]] or a["strtab"] != b["strtab"]:
                        problems.append(f"{f.name}: 回寫後代碼區或字串引用位置改變")
            except bgi_bcs.BcsError as e:
                problems.append(f"{f.name}: {e}")
        return problems
