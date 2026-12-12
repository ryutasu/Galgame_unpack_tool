"""自動翻譯（本機 Sakura 或 OpenAI 相容服務）的介面：設定、術語與人名表、翻譯範圍、背景翻譯。

後端是 galtl.tools.mt（核心負責），這裡只呼叫它：
    downloads(gpu) -> [{name, size, url, sha256, kind}]   gpu 為 "cuda" | "vulkan" | "cpu"
    setup(gpu, progress(done, total), cancel: threading.Event)   下載並解壓到 %APPDATA%/galtl/mt/
    Server().start() / stop() / status() -> {"state", "log"}      程式結束時後端自己停服務
    is_local(cfg) -> bool
    translate(project, entries, cfg, progress, cancel) -> 逐句 yield (entry, 譯文, 原因清單)
    apply(entry, 譯文, 原因清單, model)                    標「機翻待校」，已有人工譯文就跳過
    check(entry, 譯文, glossary) -> 原因清單
cfg 存在使用者本機設定 settings["mt"]：base_url（有填就不啟動本機服務）、api_key、model、batch、context_lines、opencc。
"""
from __future__ import annotations

import csv
import shutil
import threading
from collections import Counter

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton, QSpinBox,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from galtl import settings

MACHINE = "machine"           # 機翻待校
ISSUES = "mt_issues"          # Entry.meta：檢查未過的原因
WAS_MACHINE = "machine_by"    # Entry.meta：確認或改寫前的機翻來源，留一筆紀錄
ISSUES_FILTER = "!issues"     # 狀態篩選「檢查未過」的資料值
GPUS = (("cuda", "NVIDIA 顯示卡（CUDA）"), ("vulkan", "AMD／Intel 顯示卡（Vulkan）"), ("cpu", "沒有獨立顯示卡（很慢）"))
OPENCC = (("", "不轉換"), ("s2t", "簡→繁"), ("s2tw", "簡→繁（台灣字形）"), ("s2twp", "簡→繁（台灣用語）"))
STATE_TEXT = {"not_installed": "未安裝", "stopped": "未啟動", "starting": "啟動中", "running": "執行中", "error": "錯誤"}


def load_cfg() -> dict:
    return dict(settings.load().get("mt", {}))


def save_cfg(cfg: dict) -> None:
    s = settings.load()
    s["mt"] = cfg
    settings.save(s)


def size_text(n: int) -> str:
    return f"{n / 2**30:.2f} GB" if n >= 2**30 else f"{n / 2**20:.0f} MB"


def state_text(status: dict) -> str:
    return STATE_TEXT.get(status.get("state"), str(status.get("state")))


# ---- 設定與下載 ----

class MtSettingsDialog(QDialog):
    """下載本機模型（先說明大小、取得同意）、啟動/停止服務、外部位址、繁簡轉換。"""

    def __init__(self, backend, server, run_task, target_lang="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("自動翻譯設定")
        self.backend, self.server, self.run_task = backend, server, run_task
        cfg = load_cfg()
        self.url = QLineEdit(cfg.get("base_url", ""), placeholderText="留空：用本機的 Sakura 模型")
        self.model = QLineEdit(cfg.get("model", ""), placeholderText="留空：用預設模型")
        self.key = QLineEdit(cfg.get("api_key", ""), placeholderText="本機服務不用填")
        self.key.setEchoMode(QLineEdit.Password)
        self.gpu = QComboBox()
        for k, v in GPUS:
            self.gpu.addItem(v, k)
        self.gpu.setCurrentIndex(max(self.gpu.findData(cfg.get("gpu", "cuda")), 0))
        self.opencc = QComboBox()
        for k, v in OPENCC:
            self.opencc.addItem(v, k)
        default = "s2twp" if target_lang.lower() in ("zh-tw", "zh-hant", "zh_tw") else ""  # 依專案目標語言
        self.opencc.setCurrentIndex(max(self.opencc.findData(cfg.get("opencc", default)), 0))
        self.status = QLabel(wordWrap=True)
        self.info = QLabel(wordWrap=True, objectName="muted")
        self.download_btn = QPushButton("同意並下載", objectName="primary")
        self.start_btn, self.stop_btn = QPushButton("啟動"), QPushButton("停止")
        self.download_btn.clicked.connect(self.download)
        self.start_btn.clicked.connect(lambda: self.call(self.server.start))
        self.stop_btn.clicked.connect(lambda: self.call(self.server.stop))
        form = QFormLayout()
        form.addRow("顯示卡", self.gpu)
        form.addRow("外部服務位址", self.url)
        form.addRow("模型名稱", self.model)
        form.addRow("金鑰", self.key)
        form.addRow("繁簡轉換", self.opencc)
        btns = QHBoxLayout()
        for b in (self.download_btn, self.start_btn, self.stop_btn):
            btns.addWidget(b)
        btns.addStretch()
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.info)
        lay.addLayout(form)
        lay.addWidget(self.status)
        lay.addLayout(btns)
        lay.addWidget(box)
        self.url.textChanged.connect(self.refresh)
        self.gpu.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def cfg(self) -> dict:
        return {**load_cfg(), "base_url": self.url.text().strip(), "model": self.model.text().strip(),
                "api_key": self.key.text(), "gpu": self.gpu.currentData(), "opencc": self.opencc.currentData()}

    def refresh(self):
        local = self.backend.is_local(self.cfg())
        st = self.server.status()
        installed = st.get("state") != "not_installed"
        files = self.backend.downloads(self.gpu.currentData())
        total = sum(f["size"] for f in files)
        home = settings.config_dir()
        free = shutil.disk_usage(home if home.exists() else home.parent).free
        names = "\n".join(f"　・{f['name']}（{size_text(f['size'])}）" for f in files)
        self.info.setText(
            "外部服務：不下載也不啟動本機服務；翻譯時劇本原文會送到這個位址。" if not local else
            "本機模型已安裝。" if installed else
            f"第一次使用需要下載下列檔案，共 {size_text(total)}，存到 {home / 'mt'}：\n{names}\n"
            f"磁碟剩餘 {size_text(free)}。8 GB 顯存的顯示卡可以順跑。按「同意並下載」才會開始，可隨時取消。")
        self.gpu.setEnabled(local)
        self.download_btn.setVisible(local and not installed)
        self.download_btn.setEnabled(free > total)
        self.start_btn.setVisible(local and installed)
        self.stop_btn.setVisible(local and installed)
        log = st.get("log") or ""
        self.status.setText(f"服務狀態：{state_text(st)}" + (f"\n{log[-300:]}" if st.get("state") == "error" else ""))

    def call(self, fn):
        try:
            fn()
        except Exception as err:  # 啟動失敗（例如顯卡驅動）要讓使用者看到原因，不要讓設定視窗跟著關
            self.status.setText(f"失敗：{err}")
            return
        self.refresh()

    def download(self):
        gpu = self.gpu.currentData()
        save_cfg(self.cfg())

        def job(step):
            cancel = threading.Event()

            def progress(done, total):
                try:
                    step(f"下載中：{size_text(done)} / {size_text(total)}", done / total if total else None)
                except Exception:  # Task.step 在取消時丟 Cancelled：轉成後端的 cancel 事件
                    cancel.set()
            self.backend.setup(gpu, progress, cancel)
            step("完成", 1.0)  # 取消時這裡丟 Cancelled
        self.run_task("下載自動翻譯模型", job, lambda _: self.refresh(), cancel_text="取消")

    def accept(self):
        save_cfg(self.cfg())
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
        self.only_new = QCheckBox("只翻未翻譯的（停止後再按一次就是續翻）", checked=True)
        self.stale = QCheckBox("原文已變的也重翻", checked=True)
        self.only_new.toggled.connect(self.stale.setEnabled)
        self.context = QSpinBox(minimum=0, maximum=10, value=context)
        form = QFormLayout()
        form.addRow(self.only_new)
        form.addRow(self.stale)
        form.addRow("前文句數", self.context)
        lay.addLayout(form)
        lay.addWidget(QLabel("翻好的句子標為「機翻待校」；已有人工譯文的句子不會被覆蓋。\n翻譯中可以繼續編輯其他句子。",
                             objectName="muted"))
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("開始翻譯")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def scope(self) -> int:
        return self.group.checkedId()  # 0 專案、1 場景、2 選取

    def wanted(self, e) -> bool:
        if not self.only_new.isChecked():
            return e.status != "reviewed"  # 已校對的永遠不重翻
        return e.status == "untranslated" or (self.stale.isChecked() and e.status == "stale")


class MtWorker(QThread):
    """背景逐句翻譯；每句經 result 訊號回 UI 執行緒，由主視窗呼叫後端 apply 寫入。"""
    result = Signal(object, str, object)
    progress = Signal(int, int)
    failed = Signal(str)

    def __init__(self, backend, project, entries, cfg, parent=None):
        super().__init__(parent)
        self.backend, self.project, self.entries, self.cfg = backend, project, entries, cfg
        self.cancel = threading.Event()

    def run(self):
        try:
            for e, text, issues in self.backend.translate(self.project, self.entries, self.cfg,
                                                          self.progress.emit, self.cancel):
                self.result.emit(e, text, issues)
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
