"""搬進 galtl/engines/ 的原工具腳本：至少保證全部可編譯（行為未改，只改了說明裡的路徑）。"""
import py_compile
from pathlib import Path

import pytest

SCRIPTS = sorted((Path(__file__).parents[1] / "galtl").rglob("*.py"))


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_compiles(path, tmp_path):
    py_compile.compile(str(path), cfile=str(tmp_path / "x.pyc"), doraise=True)
