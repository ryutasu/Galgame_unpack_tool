"""遊戲診斷對話框：白話摘要＋完整內容，可存成文字檔交給開發者。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox

from galtl.diagnose import Report


def show_report(parent, report: Report, title: str = "遊戲診斷", intro: str = "", proceed: str = "") -> bool:
    """顯示診斷。proceed 有字時多一個繼續按鈕，按了回傳 True。"""
    box = QMessageBox(QMessageBox.Warning, title, (intro + "\n\n" if intro else "") + report.summary(), parent=parent)
    box.setDetailedText(report.text())
    go = box.addButton(proceed, QMessageBox.AcceptRole) if proceed else None
    save = box.addButton("存成文字檔…", QMessageBox.ActionRole)
    box.addButton("關閉", QMessageBox.RejectRole)
    while True:
        box.exec()
        if box.clickedButton() is not save:
            return go is not None and box.clickedButton() is go
        save_report(parent, report)


def save_report(parent, report: Report, path: str | None = None) -> Path | None:
    if path is None:
        path, _ = QFileDialog.getSaveFileName(parent, "存成診斷檔", f"{Path(report.game).name}_診斷.txt",
                                              "文字檔 (*.txt)")
        if not path:
            return None
    Path(path).write_text(report.text(), encoding="utf-8")
    return Path(path)
