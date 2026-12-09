"""主視窗：左場景清單、中原文/譯文對照表、右畫面預覽，打包按鈕。

GUI 只透過 galtl.engine 的 Engine 介面與引擎溝通，不含任何引擎專屬邏輯。
專案資料夾除了 project.json / text/（galtl.project 格式）外，GUI 另用：
    work/          引擎的 work_dir（unpack 產物，inject 寫回處）
    out/           引擎的 out_dir（repack 成品）
    preview.json   畫面預覽設定
"""
from __future__ import annotations

import importlib
import json
import pkgutil
import shutil
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QSpinBox, QSplitter, QTableView, QVBoxLayout, QWidget,
)

import galtl.engines
from galtl import engine
from galtl.project import Entry, Project, merge

STATUS_TEXT = {"untranslated": "未翻譯", "translated": "已翻譯", "reviewed": "已校對", "stale": "原文已變"}
STATUS_COLOR = {"untranslated": "#888888", "translated": "#2e7d32", "reviewed": "#1565c0", "stale": "#c62828"}
NL = "↵"  # 表格單行編輯，換行以 ↵ 顯示/輸入


def load_builtin_engines() -> None:
    # shortcut: 自行匯入 galtl.engines 下所有子套件以註冊；核心提供官方自動載入入口後改呼叫它
    for m in pkgutil.iter_modules(galtl.engines.__path__, "galtl.engines."):
        if m.ispkg:
            try:
                importlib.import_module(m.name)
            except Exception as err:  # 一個引擎壞掉不該讓整個工具開不起來
                print(f"載入引擎 {m.name} 失敗：{err}")


# ---- 與引擎往返（不碰 Qt，方便測試） ----

def create_project(game_dir: Path, root: Path, cls: type[engine.Engine]) -> Project:
    """unpack + extract；資料夾已有專案時保留舊譯文（merge）。"""
    game_dir, root = Path(game_dir), Path(root)
    old = Project.load(root) if (root / "project.json").exists() else None
    options = old.options if old and old.engine == cls.name else {}
    work = root / "work"
    shutil.rmtree(work, ignore_errors=True)  # work/ 是本工具自己的中間產物，重來比殘留安全
    work.mkdir(parents=True)
    eng = cls(options)
    eng.unpack(game_dir, work)
    entries = eng.extract(work)
    if old:
        entries = merge(old.entries, entries)
    p = Project(root, cls.name, str(game_dir), options, entries)
    p.save()
    return p


def build(p: Project) -> tuple[Path, list[str]]:
    """inject + repack + verify，回傳 (成品資料夾, 校驗問題)。"""
    eng = engine.get(p.engine)(p.options)
    work, out = p.root / "work", p.root / "out"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    eng.inject(work, p.entries)
    eng.repack(work, out)
    return out, eng.verify(work)


def wrap(text: str, fm: QFontMetrics, width: int) -> list[str]:
    """逐字折行（CJK 沒有空白可斷）。shortcut: 不做避頭尾，需要時改用引擎的排版規則。"""
    lines = []
    for para in text.split("\n"):
        cur = ""
        for ch in para:
            if cur and fm.horizontalAdvance(cur + ch) > width:
                lines.append(cur)
                cur = ""
            cur += ch
        lines.append(cur)
    return lines


# ---- 表格 ----

class EntryModel(QAbstractTableModel):
    HEADERS = ["說話人", "原文", "譯文", "狀態"]
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.all: list[Entry] = []
        self.rows: list[Entry] = []

    def set_entries(self, entries):
        self.all = entries
        self.filter()

    def filter(self, scene=None, text="", status=None):
        self.beginResetModel()
        self.rows = [e for e in self.all
                     if (scene is None or e.scene == scene)
                     and (status is None or e.status == status)
                     and (not text or text in e.source or text in e.target or text in e.speaker)]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.HEADERS[section] if orientation == Qt.Horizontal else str(section + 1)

    def data(self, index, role=Qt.DisplayRole):
        e = self.rows[index.row()]
        col = index.column()
        if role in (Qt.DisplayRole, Qt.EditRole):
            return [e.speaker, e.source.replace("\n", NL), e.target.replace("\n", NL),
                    STATUS_TEXT[e.status]][col]
        if role == Qt.ToolTipRole:
            return f"{e.id}\n{e.note}".strip()
        if role == Qt.ForegroundRole and col == 3:
            return QColor(STATUS_COLOR[e.status])

    def flags(self, index):
        f = super().flags(index)
        return f | Qt.ItemIsEditable if index.column() == 2 else f

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or index.column() != 2:
            return False
        e = self.rows[index.row()]
        target = value.replace(NL, "\n")
        if target == e.target:
            return False
        e.target = target
        e.status = "translated" if target else "untranslated"
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), 3))
        self.edited.emit()
        return True

    def set_status(self, rows, status):
        for r in rows:
            self.rows[r].status = status
        if rows:
            self.dataChanged.emit(self.index(min(rows), 3), self.index(max(rows), 3))
            self.edited.emit()


# ---- 畫面預覽（L1：只畫對話框文字） ----

class PreviewCanvas(QWidget):
    PAD = 12

    def __init__(self):
        super().__init__()
        self.text, self.box_width, self.max_lines = "", 600, 3
        self.setMinimumHeight(120)

    def lines(self):
        return wrap(self.text, QFontMetrics(self.font()), self.box_width)

    def overflow(self) -> bool:
        return len(self.lines()) > self.max_lines

    def paintEvent(self, _):
        p = QPainter(self)
        fm = QFontMetrics(self.font())
        lines = self.lines()
        box_h = self.max_lines * fm.lineSpacing() + 2 * self.PAD
        p.fillRect(0, 0, self.box_width + 2 * self.PAD, box_h, QColor(20, 20, 40, 220))
        p.setPen(QPen(QColor("#e53935") if len(lines) > self.max_lines else QColor("#9fa8da"), 2))
        p.drawRect(1, 1, self.box_width + 2 * self.PAD - 2, box_h - 2)
        p.setFont(self.font())
        for i, line in enumerate(lines):
            p.setPen(QColor("#ff5252") if i >= self.max_lines else Qt.white)
            p.drawText(self.PAD, self.PAD + fm.ascent() + i * fm.lineSpacing(), line)


class PreviewPanel(QWidget):
    DEFAULTS = {"font": "", "size": 24, "width": 600, "lines": 3}

    def __init__(self):
        super().__init__()
        self.path: Path | None = None
        self.canvas = PreviewCanvas()
        self.font_box = QFontComboBox()
        self.size = QSpinBox(minimum=8, maximum=96)
        self.width_box = QSpinBox(minimum=100, maximum=4000, singleStep=10, suffix=" px")
        self.lines_box = QSpinBox(minimum=1, maximum=20)
        self.status = QLabel()
        form = QFormLayout()
        form.addRow("字型", self.font_box)
        form.addRow("字級", self.size)
        form.addRow("對話框寬度", self.width_box)
        form.addRow("最多行數", self.lines_box)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>畫面預覽</b>"))
        lay.addLayout(form)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(self.status)
        self.load_settings(None)
        for w in (self.size, self.width_box, self.lines_box):
            w.valueChanged.connect(self.apply)
        self.font_box.currentFontChanged.connect(self.apply)

    def load_settings(self, root: Path | None):
        self.path = root / "preview.json" if root else None
        s = dict(self.DEFAULTS)
        if self.path and self.path.exists():
            s.update(json.loads(self.path.read_text(encoding="utf-8")))
        for w in (self.font_box, self.size, self.width_box, self.lines_box):
            w.blockSignals(True)
        if s["font"]:
            self.font_box.setCurrentFont(QFont(s["font"]))
        self.size.setValue(s["size"])
        self.width_box.setValue(s["width"])
        self.lines_box.setValue(s["lines"])
        for w in (self.font_box, self.size, self.width_box, self.lines_box):
            w.blockSignals(False)
        self.apply(save=False)

    def apply(self, *_, save=True):
        f = QFont(self.font_box.currentFont())
        f.setPixelSize(self.size.value())
        self.canvas.setFont(f)
        self.canvas.box_width, self.canvas.max_lines = self.width_box.value(), self.lines_box.value()
        self.refresh()
        if save and self.path:
            self.path.write_text(json.dumps({"font": f.family(), "size": self.size.value(),
                                             "width": self.width_box.value(), "lines": self.lines_box.value()},
                                            ensure_ascii=False, indent=2), encoding="utf-8")

    def set_text(self, text):
        self.canvas.text = text
        self.refresh()

    def refresh(self):
        n, m = len(self.canvas.lines()), self.canvas.max_lines
        self.status.setText(f"<span style='color:#e53935'>超框：{n} 行 / 上限 {m} 行</span>"
                            if n > m else f"{n} 行 / 上限 {m} 行")
        self.canvas.update()


# ---- 主視窗 ----

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        load_builtin_engines()
        self.project: Project | None = None
        self.setWindowTitle("Galgame 漢化工作站")
        self.resize(1400, 800)

        self.scenes = QListWidget()
        self.search = QLineEdit(placeholderText="搜尋原文／譯文／說話人")
        self.status_filter = QComboBox()
        self.status_filter.addItem("全部狀態", None)
        for k, v in STATUS_TEXT.items():
            self.status_filter.addItem(v, k)
        self.model = EntryModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.preview = PreviewPanel()
        self.pack_btn = QPushButton("打包")
        self.pack_btn.setEnabled(False)

        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.status_filter)
        top.addWidget(self.pack_btn)
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addLayout(top)
        ml.addWidget(self.table)
        split = QSplitter()
        for w in (self.scenes, mid, self.preview):
            split.addWidget(w)
        split.setSizes([200, 850, 350])
        self.setCentralWidget(split)

        menu = self.menuBar().addMenu("檔案")
        for text, key, slot in (("開啟遊戲資料夾…", QKeySequence.New, self.ask_game),
                                ("開啟專案…", QKeySequence.Open, self.ask_project),
                                ("立即存檔", QKeySequence.Save, self.save)):
            act = QAction(text, self, shortcut=key)
            act.triggered.connect(slot)
            menu.addAction(act)
        review = QAction("標為已校對", self, shortcut="Ctrl+R")
        review.triggered.connect(lambda: self.model.set_status(self.selected_rows(), "reviewed"))
        self.menuBar().addMenu("編輯").addAction(review)

        self.save_timer = QTimer(self, singleShot=True, interval=1000)
        self.save_timer.timeout.connect(self.save)
        self.model.edited.connect(self.on_edited)
        self.scenes.currentRowChanged.connect(self.apply_filter)
        self.search.textChanged.connect(self.apply_filter)
        self.status_filter.currentIndexChanged.connect(self.apply_filter)
        self.table.selectionModel().currentRowChanged.connect(self.update_preview)
        self.pack_btn.clicked.connect(self.pack)
        self.statusBar().showMessage("從「檔案 → 開啟遊戲資料夾」開始")

    # 對話框 → 實際動作（測試直接呼叫實際動作）
    def ask_game(self):
        game = QFileDialog.getExistingDirectory(self, "選擇遊戲資料夾")
        if not game:
            return
        hits = engine.detect(Path(game))
        if not hits:
            QMessageBox.warning(self, "無法辨識", "沒有任何引擎認得這個資料夾。")
            return
        labels = [f"{c.title or c.name}（信心 {s:.0%}）" for s, c in hits]
        label, ok = QInputDialog.getItem(self, "選擇引擎", "偵測到的引擎：", labels, 0, False)
        if not ok:
            return
        root = QFileDialog.getExistingDirectory(self, "選擇專案存放資料夾（建議空資料夾；已有專案會保留譯文）")
        if root:
            self.new_project(game, root, hits[labels.index(label)][1])

    def ask_project(self):
        root = QFileDialog.getExistingDirectory(self, "選擇專案資料夾（含 project.json）")
        if root:
            self.open_project(root)

    def new_project(self, game, root, cls):
        self.save()
        # shortcut: 在 UI 執行緒跑 unpack/extract，大型遊戲會卡住視窗；需要時改 QThread + 進度條
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.set_project(create_project(Path(game), Path(root), cls))
        except Exception as err:
            QMessageBox.critical(self, "解包失敗", f"{type(err).__name__}: {err}")
        finally:
            QApplication.restoreOverrideCursor()

    def open_project(self, root):
        self.save()
        try:
            p = Project.load(Path(root))
            engine.get(p.engine)
        except Exception as err:
            QMessageBox.critical(self, "開啟失敗", f"{type(err).__name__}: {err}")
            return
        self.set_project(p)

    def set_project(self, p: Project):
        self.project = p
        self.model.set_entries(p.entries)
        self.preview.load_settings(p.root)
        self.pack_btn.setEnabled(True)
        self.setWindowTitle(f"Galgame 漢化工作站 — {p.root.name}（{p.engine}）")
        self.refresh_scenes()
        self.scenes.setCurrentRow(0)
        self.statusBar().showMessage(f"專案：{p.root}（{len(p.entries)} 句）")

    def refresh_scenes(self):
        row = max(self.scenes.currentRow(), 0)
        self.scenes.blockSignals(True)
        self.scenes.clear()
        stats: dict[str, list[int]] = {}
        for e in self.project.entries:
            s = stats.setdefault(e.scene, [0, 0])
            s[0] += e.status in ("translated", "reviewed")
            s[1] += 1
        done = sum(d for d, _ in stats.values())
        self.scenes.addItem(f"全部（{done}/{len(self.project.entries)}）")
        for scene, (d, n) in stats.items():
            item = QListWidgetItem(f"{scene or '（未分場景）'}（{d}/{n}）")
            item.setData(Qt.UserRole, scene)
            self.scenes.addItem(item)
        self.scenes.setCurrentRow(row)
        self.scenes.blockSignals(False)

    def apply_filter(self, *_):
        item = self.scenes.currentItem()
        scene = item.data(Qt.UserRole) if item and self.scenes.currentRow() > 0 else None
        self.model.filter(scene, self.search.text(), self.status_filter.currentData())

    def selected_rows(self):
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def update_preview(self, cur, _=None):
        if cur.isValid():
            e = self.model.rows[cur.row()]
            self.preview.set_text(e.target or e.source)

    def on_edited(self):
        self.save_timer.start()
        self.update_preview(self.table.currentIndex())
        self.refresh_scenes()

    def save(self):
        self.save_timer.stop()
        if self.project:
            self.project.save()
            self.statusBar().showMessage("已存檔", 2000)

    def pack(self):
        self.save()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            out, problems = build(self.project)
        except Exception as err:
            QMessageBox.critical(self, "打包失敗", f"{type(err).__name__}: {err}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        if problems:
            QMessageBox.warning(self, "打包完成，但校驗有問題",
                                f"成品：{out}\n\n" + "\n".join(problems[:50]))
        else:
            QMessageBox.information(self, "打包完成", f"校驗通過。\n成品：{out}")

    def closeEvent(self, ev):
        self.save()
        super().closeEvent(ev)
