import sys

from PySide6.QtWidgets import QApplication

from . import theme
from .app import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Galgame 漢化工作站")
    theme.apply(app)
    win = MainWindow()
    if len(sys.argv) > 1:
        win.open_project(sys.argv[1])
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
