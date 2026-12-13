"""用假資料開主視窗、照預設版面截圖：python tests/gui_shots.py out.png

README 用的截圖（主畫面、輸出精靈第一步、使用說明）：
    QT_QPA_PLATFORM=offscreen:configfile=screen.json python tests/gui_shots.py --readme docs/images
（screen.json 設一個 1920×1080 的螢幕，主視窗才會用大螢幕的預設版面）

不設任何尺寸，視窗大小、分隔、字級全由 MainWindow 依螢幕自動選的預設版面決定。
Linux 可用 QT_QPA_PLATFORM=offscreen:configfile=screen.json 模擬各解析度與系統縮放（dpr）。
CI 的「介面截圖」workflow 在 Windows 上用它比對改動前後。
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
# 介面設定與譯者名稱寫到暫存處，不動使用者自己的（Windows 的 QSettings 在登錄檔，只在 CI 上跑）
os.environ["XDG_CONFIG_HOME"] = os.environ["GALTL_CONFIG_DIR"] = tempfile.mkdtemp()
if sys.platform == "win32" and not os.environ.get("CI"):
    sys.exit("會清掉這台電腦的介面設定，只在 CI 上執行")

from PySide6.QtCore import QSettings, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402
from PySide6.QtGui import QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

LINES = ["「おはようございます、先輩。今日は早いですね」", "朝の教室には、まだ誰もいなかった。",
         "「昨日の課題、もう終わりました？　わたしはまだ半分くらいで……」", "窓から差し込む光が、机の上に長い影を落としている。",
         "「放課後、図書室で一緒にやりませんか」", "そう言って、彼女は少しだけ笑った。"]
SPEAKERS = ["後輩", "", "後輩", "", "後輩", ""]
TARGETS = ["「早安，學長。今天好早呢」", "早晨的教室裡還沒有任何人。"]


def main():
    app = QApplication([])
    QSettings("galtl", "gui").clear()  # 只看預設版面
    from galtl import settings
    from galtl.gui import theme
    from galtl.gui.app import COL_TARGET, MainWindow
    from test_gui import RichEngine

    settings.set_user_name("示範")
    if os.environ.get("SHOT_FONT"):  # 例如裝上 Noto Sans TC，重現使用者電腦上的字型
        QFontDatabase.addApplicationFont(os.environ["SHOT_FONT"])
    theme.apply(app)
    from galtl.gui import i18n
    i18n.install(app, os.environ.get("SHOT_LANG"))  # zh-Hans：簡體介面
    tmp = Path(tempfile.mkdtemp())
    game = tmp / "game"
    (game / "res").mkdir(parents=True)
    (game / "x.rich").touch()
    (game / "01_序章.lines").write_text("\n".join(LINES * 4) + "\n", encoding="utf-8")
    for name, (a, b) in (("bg.png", ("#f7b7a3", "#6d6a9c")), ("bg2.png", ("#a3c9f7", "#4a5a8c"))):
        img = QImage(1280, 720, QImage.Format_RGB32)
        p = QPainter(img)
        g = QLinearGradient(0, 0, 0, 720)
        g.setColorAt(0, QColor(a))
        g.setColorAt(1, QColor(b))
        p.fillRect(img.rect(), g)
        p.end()
        img.save(str(game / "res" / name))
    girl = QImage(400, 700, QImage.Format_ARGB32)
    girl.fill(QColor(0, 0, 0, 0))
    girl.save(str(game / "res" / "girl.png"))
    (game / "res" / "v01.wav").write_bytes(b"RIFF")

    w = MainWindow()
    w.new_project(game, tmp / "proj", RichEngine).wait()
    app.processEvents()
    for e, s in zip(w.project.entries, SPEAKERS * 4):
        e.speaker = s
    w.set_project(w.project)
    for i, t in enumerate(TARGETS):
        w.model.setData(w.model.index(i, COL_TARGET), t)
    w.autosave_act.setChecked(False)
    if os.environ.get("SHOT_SIZE"):  # 固定大小，前後版本比對用
        w.resize(*map(int, os.environ["SHOT_SIZE"].split("x")))
    w.show()
    w.table.selectRow(2)
    if sys.argv[1] == "--readme":
        return readme_shots(app, w, Path(sys.argv[2]))
    out = sys.argv[1]
    QTimer.singleShot(600, lambda: (w.grab().save(out), print(out, getattr(w, "layout", ["舊版"])[0], w.size().toTuple(), w.text_pt),
                                    w.setWindowModified(False), app.quit()))
    app.exec()


def readme_shots(app, w, folder: Path):
    """全部是假資料（玩具引擎、漸層背景、自寫台詞），不含任何遊戲內容。"""
    from galtl.gui.export import ExportWizard
    from galtl.gui.manual import show_help
    folder.mkdir(parents=True, exist_ok=True)

    def grab(widget, name):
        widget.show()
        for _ in range(5):
            app.processEvents()
        widget.grab().save(str(folder / name))
        print(folder / name)

    import time
    end = time.time() + 3  # 等預覽圖在背景載入完
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    w.statusBar().clearMessage()  # 狀態列會顯示暫存的專案路徑
    grab(w, "main.png")
    wiz = ExportWizard(w.project, True, w)  # 支援免轉區時的預設畫面
    grab(wiz, "export_wizard.png")
    wiz.close()
    grab(show_help(w, "export"), "manual.png")
    w.setWindowModified(False)


if __name__ == "__main__":
    main()
