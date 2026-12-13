import multiprocessing
import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

from . import i18n, theme
from .app import MainWindow

ICON = Path(__file__).with_name("icon.png")


def self_test() -> int:
    """打包後的冒煙測試：引擎、內附設定檔、預覽子行程、視窗都能起來就回 0。"""
    from concurrent.futures import ProcessPoolExecutor

    from galtl import engine
    from .app import engine_names

    names = sorted(engine.engines())
    presets = {n: list(c.presets()) for n, c in engine.engines().items()}
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        child = pool.submit(engine_names).result(timeout=120)
    from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401  確認多媒體模組有打包進去
    import tempfile
    from galtl.tools import fontgen
    with tempfile.TemporaryDirectory() as tmp:
        font_ok = fontgen.self_check(tmp)  # fontTools 的表格模組是動態載入，確認有打包進去
    base = fontgen.bundled_font()  # 打包版要內附底字型，從原始碼執行可以沒有
    frozen = getattr(sys, "frozen", False)
    font_ok = font_ok and (base is not None or not frozen)
    from galtl.engines.bgi.engine import BgiEngine
    from galtl.tools import compat
    compat_ok = compat.available(BgiEngine) or not frozen  # 打包版要內附相容元件，從原始碼執行可以沒有
    from galtl.tools import zhconv
    opencc_ok = (zhconv.convert("软件", "zh-Hans", "zh-Hant") == "軟體"  # OpenCC 字典檔是資料檔，確認有打包進去
                 and zhconv.convert("軟體", "zh-Hant", "zh-Hans") == "软件")
    ui_ok = bool(i18n.catalog()["literals"])  # 打包版靠建置時產生的 ui_strings.json
    MainWindow().close()
    print("engines", names, "presets", presets, "child", child, "fontgen", font_ok, "base font", base,
          "compat", compat_ok, "opencc", opencc_ok, "ui strings", ui_ok)
    return 0 if (names and names == child and any(presets.values()) and font_ok and compat_ok and opencc_ok
                 and ui_ok and ICON.is_file()) else 1


def main() -> int:
    # 高 DPI：照系統縮放比例原樣放大（150% 就是 1.5 倍，不四捨五入成 2 倍）
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    scale = float(QSettings("galtl", "gui").value("ui_scale", 1.0))  # 檢視 → 介面縮放，重開生效
    if scale != 1.0 and "QT_SCALE_FACTOR" not in os.environ:
        os.environ["QT_SCALE_FACTOR"] = str(scale)
    app = QApplication(sys.argv)
    if "--self-test" in sys.argv:
        return self_test()
    app.setApplicationName("YumeTrans")
    app.setWindowIcon(QIcon(str(ICON)))
    theme.apply(app)
    i18n.install(app)  # 檢視 → 介面語言選了簡體時
    win = MainWindow()
    if len(sys.argv) > 1:
        win.open_project(sys.argv[1])
    win.show()
    return app.exec()


if __name__ == "__main__":
    multiprocessing.freeze_support()  # PyInstaller 打包後預覽用的子行程需要
    sys.exit(main())
