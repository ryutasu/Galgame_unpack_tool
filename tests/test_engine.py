"""用一個玩具引擎走完整條 detect → unpack → extract → inject → repack → verify，
同時當作新引擎的寫法範例。"""
from pathlib import Path

import pytest

from galtl import engine
from galtl.engine import Engine
from galtl.project import Entry, Project, merge


@engine.register
class LinesEngine(Engine):
    """遊戲目錄裡的 *.lines：每行一句 UTF-8 原文。"""
    name = "test-lines"

    @classmethod
    def detect(cls, game_dir):
        return 1.0 if any(game_dir.glob("*.lines")) else 0.0

    def unpack(self, game_dir, work_dir):
        for f in game_dir.glob("*.lines"):
            (work_dir / f.name).write_bytes(f.read_bytes())

    def extract(self, work_dir):
        return [Entry(f"{f.stem}#{i}", line, scene=f.stem)
                for f in sorted(work_dir.glob("*.lines"))
                for i, line in enumerate(f.read_text(encoding="utf-8").splitlines())]

    def inject(self, work_dir, entries):
        by_scene = {}
        for e in entries:
            by_scene.setdefault(e.scene, []).append(e.target or e.source)
        for scene, lines in by_scene.items():
            (work_dir / f"{scene}.lines").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def repack(self, work_dir, out_dir):
        for f in work_dir.glob("*.lines"):
            (out_dir / f.name).write_bytes(f.read_bytes())

    def verify(self, work_dir):
        return []


def test_full_roundtrip(tmp_path: Path):
    game, work, out, proj = (tmp_path / n for n in ("game", "work", "out", "proj"))
    for d in (game, work, out):
        d.mkdir()
    (game / "s01.lines").write_text("おはよう\nさようなら\n", encoding="utf-8")

    (score, cls), *_ = engine.detect(game)
    assert cls is LinesEngine and score == 1.0

    eng = cls()
    eng.unpack(game, work)
    p = Project(proj, cls.name, str(game), entries=eng.extract(work))
    p.entries[0].target, p.entries[0].status = "早安", "translated"
    p.save()

    p = Project.load(proj)
    eng.inject(work, p.entries)
    eng.repack(work, out)
    assert (out / "s01.lines").read_text(encoding="utf-8") == "早安\nさようなら\n"
    assert (game / "s01.lines").read_text(encoding="utf-8") == "おはよう\nさようなら\n"  # 遊戲目錄不動
    assert eng.verify(work) == []
    # 重新抽取（work 已注入）→ id 穩定，合併後譯文還在
    assert merge(p.entries, LinesEngine().extract(game))[0].target == "早安"


def test_detect_skips_zero(tmp_path):
    assert all(cls is not LinesEngine for _, cls in engine.detect(tmp_path))


def test_register_rules():
    assert engine.get("test-lines") is LinesEngine
    with pytest.raises(ValueError):
        engine.register(type("Nameless", (LinesEngine,), {"name": ""}))
    with pytest.raises(ValueError):
        engine.register(type("Dup", (LinesEngine,), {}))


def test_builtin_engines_autoload(tmp_path, monkeypatch):
    """engines() 會自動匯入 galtl/engines/ 下的子套件，不需呼叫端手動 import。"""
    import sys
    import galtl.engines

    pkg = tmp_path / "autoload_demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from galtl.engine import _REGISTRY, register\n"
        "LinesEngine = _REGISTRY['test-lines']\n"
        "@register\n"
        "class Demo(LinesEngine):\n"
        "    name = 'autoload-demo'\n", encoding="utf-8")
    (tmp_path / "legacy_no_init").mkdir()  # 沒有 __init__.py 的舊腳本目錄不會被匯入
    monkeypatch.setattr(galtl.engines, "__path__", [*galtl.engines.__path__, str(tmp_path)])
    monkeypatch.delitem(sys.modules, "galtl.engines.autoload_demo", raising=False)
    try:
        assert "autoload-demo" in engine.engines()
        assert "galtl.engines.legacy_no_init" not in sys.modules
    finally:
        engine._REGISTRY.pop("autoload-demo", None)


def test_progress_and_resource_defaults(tmp_path):
    seen = []
    eng = LinesEngine(progress=lambda stage, frac: seen.append((stage, frac)))
    eng.report("解包", 0.5)
    eng.report("掃描")
    assert seen == [("解包", 0.5), ("掃描", None)]
    LinesEngine().report("沒人聽也不出錯", 1.0)
    assert eng.resource(tmp_path, "bg01") is None  # 預設不提供預覽資源


def test_presets_from_config_files():
    assert LinesEngine.presets() == {}  # tests/ 底下沒有 config_*.json
    bgi = engine.get("bgi").presets()
    label = next(k for k in bgi if k.startswith("houkago"))
    assert "preview" in bgi[label]
