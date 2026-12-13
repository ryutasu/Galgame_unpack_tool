"""自動翻譯（本機 Sakura 或 OpenAI 相容服務）的介面：設定與下載、術語與人名表、翻譯範圍、背景翻譯。

下載、啟動服務、翻譯、檢查與寫入規則都在後端 galtl.tools.mt；這裡只呼叫它的公開介面
（downloads、setup、Config、is_local、Server、translate、apply、check），測試用同介面的假物件。
"""
from __future__ import annotations

import csv
import shutil
import threading
from collections import Counter
from dataclasses import replace
from pathlib import Path

import time

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QProgressBar, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton, QButtonGroup, QSpinBox,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .manual import show_help
from .i18n import tr  # 表格儲存格不經過元件 setter，簡體介面要自己轉


MACHINE = "machine"           # 機翻待校
ISSUES = "mt_issues"          # Entry.meta：檢查未過的原因（後端寫入）
WAS_MACHINE = "machine_by"    # Entry.meta：確認或改寫前的機翻來源，留一筆紀錄
ISSUES_FILTER = "!issues"     # 狀態篩選「檢查未過」的資料值
GPUS = (("cuda", "NVIDIA 顯示卡（CUDA）"), ("vulkan", "AMD／Intel 顯示卡（Vulkan）"), ("cpu", "沒有獨立顯示卡（很慢）"))
CONVERT = (("", "依專案目標語言"), ("none", "不轉換"), ("s2t", "簡→繁"), ("s2tw", "簡→繁（台灣字形）"),
           ("s2twp", "簡→繁（台灣用語）"))
STATE_TEXT = {"not_installed": "未安裝", "stopped": "未啟動", "starting": "啟動中", "running": "執行中", "error": "錯誤"}


def size_text(n: int) -> str:
    return "大小未知" if not n else f"{n / 2**30:.2f} GB" if n >= 2**30 else f"{n / 2**20:.0f} MB"


def free_space(path: Path) -> int:
    while not path.exists() and path.parent != path:  # 資料夾還沒建：看它所在的磁碟
        path = path.parent
    return shutil.disk_usage(path).free


def state_text(status: dict) -> str:
    return STATE_TEXT.get(status.get("state"), str(status.get("state")))


def combo(items, current) -> QComboBox:
    c = QComboBox()
    for k, v in items:
        c.addItem(v, k)
    c.setCurrentIndex(max(c.findData(current), 0))
    return c


# ---- 設定與下載 ----

class MtSettingsDialog(QDialog):
    """下載本機模型（先說明大小、取得同意）、啟動/停止服務、外部位址、繁簡轉換。存回 Config。"""

    def __init__(self, backend, server, run_task, open_downloads, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自動翻譯設定")
        self.backend, self.server, self.run_task, self.open_downloads = backend, server, run_task, open_downloads
        self.base = backend.Config.load()
        self.url = QLineEdit(self.base.base_url, placeholderText="留空：用本機的 Sakura 模型")
        self.model = QLineEdit(self.base.model)
        self.key = QLineEdit(self.base.api_key, placeholderText="本機服務不用填")
        self.key.setEchoMode(QLineEdit.Password)
        self.gpu = combo(GPUS, self.base.backend)
        self.convert = combo(CONVERT, self.base.convert)
        self.status = QLabel(wordWrap=True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info = QLabel(wordWrap=True, objectName="muted")
        self.download_btn = QPushButton("同意並下載", objectName="primary")
        self.start_btn, self.stop_btn = QPushButton("啟動"), QPushButton("停止")
        self.where = QLabel(wordWrap=True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        move_btn, gguf_btn = QPushButton("變更位置…"), QPushButton("使用已下載的模型檔…")
        move_btn.clicked.connect(lambda: self.choose_home())
        gguf_btn.clicked.connect(lambda: self.choose_gguf())
        self.download_btn.clicked.connect(self.download)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(lambda: (self.server.stop(), self.refresh()))
        form = QFormLayout()
        place = QHBoxLayout()
        place.addWidget(self.where, 1)
        place.addWidget(move_btn)
        place.addWidget(gguf_btn)
        form.addRow("存放位置", place)
        form.addRow("顯示卡", self.gpu)
        form.addRow("外部服務位址", self.url)
        form.addRow("模型名稱", self.model)
        form.addRow("金鑰", self.key)
        form.addRow("繁簡轉換", self.convert)
        btns = QHBoxLayout()
        for b in (self.download_btn, self.start_btn, self.stop_btn):
            btns.addWidget(b)
        btns.addStretch()
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.addButton("說明", QDialogButtonBox.HelpRole).clicked.connect(lambda: show_help(self, "mt"))
        lay = QVBoxLayout(self)
        lay.addWidget(self.info)
        lay.addLayout(form)
        lay.addWidget(self.status)
        lay.addLayout(btns)
        lay.addWidget(box)
        self.url.textChanged.connect(self.refresh)
        self.gpu.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def cfg(self):
        return replace(self.base, base_url=self.url.text().strip(), model=self.model.text().strip() or self.base.model,
                       api_key=self.key.text(), backend=self.gpu.currentData(), convert=self.convert.currentData())

    def refresh(self):
        local = self.backend.is_local(self.cfg())
        st = self.server.status()
        installed = st.get("state") != "not_installed"
        cfg = self.cfg()
        files = [f for f in self.backend.downloads(self.gpu.currentData())
                 if not (cfg.model_path and f["kind"] == "model")]  # 自選模型檔：只需下載程式
        total = sum(f["size"] for f in files)
        home = self.backend.home(cfg)
        free = free_space(home)
        model = f"\n模型檔：{cfg.model_path}（自選）" if cfg.model_path else ""
        self.where.setText(f"{home}（剩餘 {size_text(free)}）" + ("" if cfg.home else "　建議位置，尚未選定") + model)
        n = sum(not f["size"] for f in files)
        unknown = f"（另有 {n} 個檔案大小未知）" if n else ""
        names = "\n".join(f"　・{f['name']}（{size_text(f['size'])}）" for f in files)
        self.info.setText(
            "外部服務：不下載也不啟動本機服務；翻譯時劇本原文會送到這個位址。" if not local else
            "本機模型已安裝。" if installed else
            f"第一次使用需要下載下列檔案，共約 {size_text(total)}{unknown}，存到上面的存放位置：\n{names}\n"
            f"磁碟剩餘 {size_text(free)}。8 GB 顯存的顯示卡可以順跑。按「同意並下載」才會開始，可隨時取消。")
        self.gpu.setEnabled(local)
        self.download_btn.setVisible(local and not installed)
        self.download_btn.setEnabled(free > total)
        self.start_btn.setVisible(local and installed)
        self.stop_btn.setVisible(local and installed)
        err = st.get("error") or (st.get("log") or "")[-300:] if st.get("state") == "error" else ""
        self.status.setText(f"服務狀態：{state_text(st)}" + (f"\n{err}" if err else ""))

    def start(self):
        self.cfg().save()
        self.server.cfg = self.cfg()  # 還沒啟動：照畫面上的設定（例如剛換的顯示卡後端）啟動
        self.run_task("啟動本機翻譯服務（第一次約需一分鐘）", lambda step: self.server.start(),
                      lambda _: self.refresh())

    def choose_home(self, folder=None) -> bool:
        """選存放位置（只切換，不搬檔）；新位置沒有檔案就顯示未安裝。回傳 False 表示使用者取消。"""
        if folder is None:
            old = self.backend.home(self.cfg())
            start = old if old.exists() else old.parent
            folder = QFileDialog.getExistingDirectory(self, "選擇自動翻譯模型的存放資料夾（約需 5 GB）", str(start))
        if not folder:
            return False
        self.server.stop()
        self.base = replace(self.cfg(), home=folder)
        self.base.save()
        self.server.cfg = self.base
        self.refresh()
        return True

    def choose_gguf(self, path=None):
        path = path or QFileDialog.getOpenFileName(self, "選擇已下載的模型檔", "", "GGUF 模型 (*.gguf)")[0]
        if not path:
            return
        self.server.stop()
        self.model.setText(Path(path).stem)  # 模型名照檔名
        self.base = replace(self.cfg(), model_path=path)
        self.base.save()
        self.server.cfg = self.base
        self.refresh()

    def download(self):
        if not self.cfg().home and not self.choose_home():  # 第一次下載前先讓使用者選位置，不預設塞進 C 槽
            return
        self.cfg().save()
        self.open_downloads(self.gpu.currentData(), self.refresh)

    def accept(self):
        self.cfg().save()
        super().accept()


# ---- 術語與人名表 ----

KINDS = (("terms", "術語"), ("names", "人名"))


class GlossaryDialog(QDialog):
    """兩個分頁（術語、人名），欄位：原文、譯文、備註。glossary() 回傳 Project.glossary 的格式：
    {"terms": [{"src", "dst", "note"}], "names": [...]}。"""

    def __init__(self, glossary: dict, speakers: Counter, parent=None):
        super().__init__(parent)
        self.setWindowTitle("術語與人名表")
        self.resize(720, 520)
        self.speakers = speakers
        self.tabs = QTabWidget()
        self.tables = {}
        for kind, label in KINDS:
            t = QTableWidget(0, 3)
            t.setHorizontalHeaderLabels(["原文", "譯文", "備註"])
            t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            t.verticalHeader().hide()
            t.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.tables[kind] = t
            self.tabs.addTab(t, label)
            for x in glossary.get(kind, []):
                self.add_row(kind, x.get("src", ""), x.get("dst", ""), x.get("note", ""))
        self.search = QLineEdit(placeholderText="搜尋")
        self.search.textChanged.connect(self.filter)
        bar = QHBoxLayout()
        for text, slot in (("新增", lambda: self.add_row(self.kind(), edit=True)), ("刪除", self.delete),
                           ("從說話人帶入…", self.from_speakers), ("匯入 CSV…", lambda: self.import_csv()),
                           ("匯出 CSV…", lambda: self.export_csv())):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addWidget(self.search, 1)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.addButton("說明", QDialogButtonBox.HelpRole).clicked.connect(lambda: show_help(self, "mt"))
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(self.tabs)
        lay.addWidget(box)

    def kind(self) -> str:
        return KINDS[self.tabs.currentIndex()][0]

    def add_row(self, kind, src="", dst="", note="", edit=False):
        t = self.tables[kind]
        r = t.rowCount()
        t.insertRow(r)
        for c, v in enumerate((src, dst, note)):
            t.setItem(r, c, QTableWidgetItem(v))
        if edit:
            t.editItem(t.item(r, 0))

    def delete(self):
        t = self.tables[self.kind()]
        for r in sorted({i.row() for i in t.selectedIndexes()}, reverse=True):
            t.removeRow(r)

    def filter(self, text):
        for t in self.tables.values():
            for r in range(t.rowCount()):
                t.setRowHidden(r, bool(text) and not any(text in t.item(r, c).text() for c in range(3)))

    def glossary(self) -> dict:
        out = {}
        for kind, t in self.tables.items():
            rows = ([t.item(r, c).text().strip() for c in range(3)] for r in range(t.rowCount()))
            out[kind] = [{"src": a, "dst": b, "note": n} for a, b, n in rows if a]
        return out

    def from_speakers(self):
        """列出專案裡的說話人與出現次數，勾選的加進人名表。"""
        have = {x["src"] for x in self.glossary()["names"]}
        dlg = QDialog(self)
        dlg.setWindowTitle("從說話人帶入")
        lst = QListWidget()
        for name, n in self.speakers.most_common():
            if name not in have:
                item = QListWidgetItem(f"{name}（{n} 句）")
                item.setData(Qt.UserRole, name)
                item.setCheckState(Qt.Checked)
                lst.addItem(item)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(lst)
        lay.addWidget(box)
        if dlg.exec() == QDialog.Accepted:
            self.add_names([lst.item(i).data(Qt.UserRole) for i in range(lst.count())
                            if lst.item(i).checkState() == Qt.Checked])

    def add_names(self, names):
        self.tabs.setCurrentIndex(1)
        for name in names:
            self.add_row("names", name)

    def import_csv(self, path=None):
        path = path or QFileDialog.getOpenFileName(self, "匯入術語表", "", "CSV (*.csv)")[0]
        if not path:
            return
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                kind = "names" if row.get("kind") in ("names", "name", "人名") else "terms"
                self.add_row(kind, row.get("src", ""), row.get("dst", ""), row.get("note", ""))

    def export_csv(self, path=None):
        path = path or QFileDialog.getSaveFileName(self, "匯出術語表", "glossary.csv", "CSV (*.csv)")[0]
        if not path:
            return
        with open(path, "w", encoding="utf-8-sig", newline="") as f:  # 帶 BOM：Excel 直接開不亂碼
            w = csv.DictWriter(f, ["kind", "src", "dst", "note"])
            w.writeheader()
            w.writerows({"kind": k, **x} for k, xs in self.glossary().items() for x in xs)


# ---- 翻譯範圍與背景翻譯 ----

class TranslateDialog(QDialog):
    def __init__(self, scene: str | None, selected: int, context: int = 3, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自動翻譯")
        self.group = QButtonGroup(self)
        lay = QVBoxLayout(self)
        for i, (text, ok) in enumerate((("整個專案", True), (f"目前場景：{scene}", scene is not None),
                                        (f"選取的 {selected} 句", selected > 0))):
            b = QRadioButton(text, enabled=ok)
            self.group.addButton(b, i)
            lay.addWidget(b)
        self.group.button(2 if selected > 1 else 1 if scene is not None else 0).setChecked(True)
        self.redo = QCheckBox("機翻待校的也重翻")
        self.context = QSpinBox(minimum=0, maximum=10, value=context)
        form = QFormLayout()
        form.addRow(QLabel("只翻未翻譯的句子；停止後再按一次就是續翻。", objectName="muted"))
        form.addRow(self.redo)
        form.addRow("前文句數", self.context)
        lay.addLayout(form)
        lay.addWidget(QLabel("翻好的句子標為「機翻待校」；已有人工譯文的句子不會被覆蓋。\n翻譯中可以繼續編輯其他句子。",
                             objectName="muted"))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("開始翻譯")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.addButton("說明", QDialogButtonBox.HelpRole).clicked.connect(lambda: show_help(self, "mt"))
        lay.addWidget(box)

    def scope(self) -> int:
        return self.group.checkedId()  # 0 專案、1 場景、2 選取

    def wanted(self, e) -> bool:
        """和後端 translate() 的篩選一致，只用來事先算有幾句要翻。"""
        return e.status == "untranslated" or (self.redo.isChecked() and e.status == MACHINE)


class MtWorker(QThread):
    """背景逐句翻譯；每句經 result 訊號回 UI 執行緒，由主視窗呼叫後端 apply 寫入。"""
    result = Signal(object, str, object)
    progress = Signal(int, int)
    failed = Signal(str)

    def __init__(self, backend, server, project, entries, cfg, redo, parent=None):
        super().__init__(parent)
        self.backend, self.server, self.project, self.entries, self.cfg = backend, server, project, entries, cfg
        self.redo = redo
        self.cancel = threading.Event()

    def run(self):
        try:
            if self.backend.is_local(self.cfg):
                self.server.start()  # 會等到服務就緒（最長數分鐘），所以放在背景執行緒
            for e, text, issues in self.backend.translate(self.project, self.entries, self.cfg, self.progress.emit,
                                                          self.cancel, redo=self.redo):
                self.result.emit(e, text, issues)
        except self.backend.Cancelled:
            pass
        except Exception as err:
            self.failed.emit(f"{type(err).__name__}: {err}")


class MtBar(QWidget):
    """狀態列：服務狀態、翻譯進度與停止鈕。"""

    def __init__(self):
        super().__init__()
        self.label = QLabel()
        self.stop = QPushButton("停止翻譯")
        self.stop.hide()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.addWidget(self.label)
        lay.addWidget(self.stop)


# ---- 下載視窗 ----

class DownloadWorker(QThread):
    """依序下載 items[start:]；每項經後端 install()（下載、驗雜湊、解壓）。暫停與取消都靠 cancel 事件，.part 留著續傳。"""
    progress = Signal(int, object, object)   # 列, 已完成, 總數（位元組可能超過 int32，用 object）
    state = Signal(int, str)                 # 列, done / paused / failed:原因

    def __init__(self, backend, gpu, items, start, parent=None):
        super().__init__(parent)
        self.backend, self.gpu, self.items, self.start_row = backend, gpu, items, start
        self.cancel = threading.Event()

    def run(self):
        for row in range(self.start_row, len(self.items)):
            try:
                self.backend.install(self.items[row], self.gpu, lambda d, t, r=row: self.progress.emit(r, d, t),
                                     self.cancel)
            except self.backend.Cancelled:
                self.state.emit(row, "paused")
                return
            except Exception as err:  # 網路斷線、雜湊不符等：停在這一項，讓使用者按重試
                self.state.emit(row, f"failed:{err}")
                return
            self.state.emit(row, "done")


class DownloadWindow(QDialog):
    """下載自動翻譯模型：每個檔案的大小、進度、速度、剩餘時間與狀態；可暫停/繼續、取消、重試、開啟資料夾。
    關掉視窗下載照常在背景進行，從狀態列的下載鈕再叫出來。"""
    COLS = ("檔案", "大小", "進度", "速度", "剩餘時間", "狀態")
    changed = Signal()  # 狀態變了（狀態列跟著更新）

    def __init__(self, backend, gpu, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("下載自動翻譯模型")
        self.resize(820, 260)
        self.backend, self.gpu, self.items = backend, gpu, items
        self.worker: DownloadWorker | None = None
        self.row = 0                       # 目前（或下一個）要下載的列
        self.states = ["等待中"] * len(items)
        self.samples: list[tuple[float, int]] = []  # 目前這一列的 (時間, 已完成)，算速度用
        self.done_bytes = [0] * len(items)
        self.totals = [f["size"] for f in items]
        self.on_done = []
        self.summary = QLabel(objectName="muted")
        t = self.table = QTableWidget(len(items), len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for r, f in enumerate(items):
            t.setItem(r, 0, QTableWidgetItem(f["name"]))
            bar = QProgressBar(maximum=1000, textVisible=True)
            t.setCellWidget(r, 2, bar)
            for c in (1, 3, 4, 5):
                t.setItem(r, c, QTableWidgetItem(tr(self.states[r]) if c == 5 else ""))
            self.show_row(r)
        self.pause_btn = QPushButton("暫停")
        self.cancel_btn = QPushButton("取消下載")
        self.retry_btn = QPushButton("重試", objectName="primary")
        folder_btn = QPushButton("開啟存放資料夾")
        hide_btn = self.hide_btn = QPushButton("關閉")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.cancel_btn.clicked.connect(self.cancel_all)
        self.retry_btn.clicked.connect(self.resume)
        folder_btn.clicked.connect(self.open_folder)
        hide_btn.clicked.connect(self.reject)  # 只是收起視窗；下載中的話照常在背景進行
        self.retry_btn.hide()
        btns = QHBoxLayout()
        for b in (self.pause_btn, self.retry_btn, self.cancel_btn, folder_btn):
            btns.addWidget(b)
        btns.addStretch()
        btns.addWidget(hide_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(t)
        lay.addWidget(self.summary)
        lay.addLayout(btns)
        self.ticker = QTimer(self, interval=1000)  # 沒有新資料時速度也要往下掉
        self.ticker.timeout.connect(lambda: self.show_row(self.row) if self.row < len(self.items) else None)

    # 狀態
    def running(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def complete(self) -> bool:
        return all(s == "完成" for s in self.states)

    def percent(self) -> int:
        total = sum(self.totals)
        return int(sum(self.done_bytes) * 100 / total) if total else 0

    def resume(self):
        if self.running() or self.complete():
            return
        self.row = next(i for i, s in enumerate(self.states) if s != "完成")
        for r in range(self.row, len(self.items)):
            self.set_state(r, "等待中")
        self.samples = []
        w = self.worker = DownloadWorker(self.backend, self.gpu, self.items, self.row, self)
        w.progress.connect(self.on_progress)
        w.state.connect(self.on_state)
        w.finished.connect(self.update_buttons)
        self.set_state(self.row, "下載中")
        self.ticker.start()
        w.start()
        self.update_buttons()

    def toggle_pause(self):
        if self.running():
            self.worker.cancel.set()  # 後端丟 Cancelled，.part 留著
        else:
            self.resume()

    def cancel_all(self):
        """停止並刪掉還沒下載完的暫存檔（已完成的檔案保留）。"""
        if self.running():
            self.worker.cancel.set()
            self.worker.wait()
        home = self.backend.home()
        for r, f in enumerate(self.items):
            if self.states[r] != "完成":
                for d in (home, home / "downloads"):
                    (d / (f["name"] + ".part")).unlink(missing_ok=True)
                self.done_bytes[r] = 0
                self.set_state(r, "已取消")
        self.update_buttons()

    def open_folder(self):
        home = self.backend.home()
        home.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(home)))

    # 進度
    def on_progress(self, row, done, total):
        if row != self.row:
            self.row, self.samples = row, []
            self.set_state(row, "下載中")
        now = time.monotonic()
        self.samples = [x for x in self.samples if now - x[0] < 3] + [(now, done)]  # 近 3 秒的平均速度
        self.done_bytes[row] = done
        if total:
            self.totals[row] = total
        self.show_row(row)

    def on_state(self, row, state):
        if state == "done":
            self.done_bytes[row] = self.totals[row] or self.done_bytes[row]
            self.set_state(row, "完成")
            if row + 1 < len(self.items):
                self.row, self.samples = row + 1, []
                self.set_state(self.row, "下載中")
        elif state == "paused":
            self.set_state(row, "已暫停")
        else:
            self.set_state(row, f"失敗：{state.split(':', 1)[1]}")
        self.show_row(row)
        if self.complete():
            self.ticker.stop()
            for fn in self.on_done:
                try:
                    fn()
                except RuntimeError:  # 設定視窗已經關了
                    pass

    def set_state(self, row, text):
        self.states[row] = text
        self.table.item(row, 5).setText(tr(text))
        self.update_buttons()

    def speed(self) -> float:
        if len(self.samples) < 2 or time.monotonic() - self.samples[-1][0] > 3:
            return 0.0
        (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
        return (d1 - d0) / (t1 - t0) if t1 > t0 else 0.0

    def show_row(self, r):
        t, done, total = self.table, self.done_bytes[r], self.totals[r]
        t.item(r, 1).setText(tr(size_text(total)))
        bar = t.cellWidget(r, 2)
        bar.setValue(int(done * 1000 / total) if total else 0)
        bar.setFormat(f"{done * 100 / total:.1f}%" if total else size_text(done) if done else "")
        live = r == self.row and self.states[r] == "下載中"
        v = self.speed() if live else 0.0
        t.item(r, 3).setText(f"{size_text(int(v))}/s" if v else "")
        left = (total - done) / v if v and total else 0
        t.item(r, 4).setText(tr(f"{int(left // 60)} 分 {int(left % 60)} 秒") if left else "")
        self.summary.setText(f"共 {size_text(sum(self.totals))}，已完成 {self.percent()}%　存放位置：{self.backend.home()}")

    def update_buttons(self):
        running = self.running()
        failed = any(s.startswith("失敗") for s in self.states)
        done = self.complete()
        self.pause_btn.setText("暫停" if running else "繼續")
        self.pause_btn.setVisible(not done and not failed)
        self.retry_btn.setVisible(failed and not running)
        self.cancel_btn.setEnabled(not done)
        self.hide_btn.setText("關閉（在背景繼續下載）" if running else "關閉")
        self.changed.emit()

    def status_text(self) -> str:
        if self.complete():
            return "模型下載完成"
        if any(s.startswith("失敗") for s in self.states):
            return "模型下載失敗"
        return f"下載模型 {self.percent()}%" + ("" if self.running() else "（已暫停）")
