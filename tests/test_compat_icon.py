"""啟動檔圖示：把遊戲主程式的圖示複製到啟動檔（Windows 才做，失敗不影響輸出）。"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from galtl.tools import compat


@pytest.mark.skipif(sys.platform != "win32", reason="資源更新 API 只有 Windows 有")
def test_copy_icon_matches_source_and_still_runs(tmp_path):
    src = Path(sys.executable)  # python.exe 有圖示
    dst = tmp_path / "launcher.exe"
    shutil.copy(Path(r"C:\Windows\System32\whoami.exe"), dst)
    want = compat.read_icon(src)
    assert want and want[1]
    assert compat.copy_icon(src, dst)
    got = compat.read_icon(dst)
    assert got[0] == want[0] and got[1] == want[1]
    assert subprocess.run([str(dst)], capture_output=True).returncode == 0


def test_copy_icons_reports_failure_without_raising(tmp_path):
    game, dest = tmp_path / "game", tmp_path / "out"
    game.mkdir(), dest.mkdir()
    (game / "Game.exe").write_bytes(b"MZ not a real exe")  # 沒有圖示資源
    for n in ("Game_CHT.exe", "Game_CHS.exe"):
        (dest / n).write_bytes(b"launcher")
    assert compat.copy_icons(dest, game, ["zh-Hant", "zh-Hans"]) == ["Game_CHT.exe", "Game_CHS.exe"]
    assert (dest / "Game_CHT.exe").read_bytes() == b"launcher"
