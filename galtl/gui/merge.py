"""「合併譯文」視窗：把組員的專案、譯文包或漢化版遊戲合併進本專案（galtl.collab 的介面）。

流程：加入來源 → 開始合併（只有一份或內容一致的直接採用並存檔）→ 衝突逐條或批次決議 → 寫回。
合併進度存在 <專案>/.merge/session.json，關掉視窗下次再開會接著處理。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QRadioButton, QScrollArea,
    QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from galtl import collab, settings
from galtl.project import Project

from .app import STATUS_TEXT, Task, fail_text
from .manual import show_help

SOURCE_HINT = ("譯文包請選 .galtr 檔；組員的專案請選含 project.json 的資料夾；漢化版遊戲請選遊戲資料夾，"
               "而且要是同一款遊戲。")

STRATEGIES = [("優先已校對", "reviewed"), ("優先最新", "newest")]


def when(ts: str) -> str:
    return ts.replace("T", " ").rstrip("Z")[:16] if ts else "時間不明"


class MergeDialog(QDialog):
    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("合併譯文")
        self.resize(1200, 780)
        self.project = project
        self.by_id = {e.id: e for e in project.entries}
        self.sources: list[collab.Source] = []
        self.session: collab.MergeSession | None = None
        self.changed = False  # 本專案條目被改過，主視窗要重新整理
        self.task: Task | None = None

        # 來源
        self.source_list = QListWidget()
        self.source_list.setMaximumHeight(80)
        buttons = QHBoxLayout()
        for text, slot in (("加入專案資料夾…", self.add_project), ("加入譯文包…", self.add_pack),
                           ("加入漢化版遊戲…", self.add_game)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, f=slot: f())
            buttons.addWidget(b)
        self.remove_btn = QPushButton("移除")
        self.remove_btn.clicked.connect(self.remove_source)
        buttons.addWidget(self.remove_btn)
        buttons.addStretch()
        self.merge_btn = QPushButton("開始合併", objectName="primary", enabled=False)
        self.merge_btn.clicked.connect(lambda: self.run_merge())
        buttons.addWidget(self.merge_btn)
        self.summary = QLabel("先加入組員交來的專案資料夾、譯文包（.galtr）或漢化版遊戲資料夾。", objectName="muted")
        self.summary.setWordWrap(True)

        # 衝突
        self.conflict_list = QListWidget()
        self.conflict_list.currentRowChanged.connect(self.show_conflict)
        self.entry_info = QLabel(objectName="muted")
        self.entry_source = QPlainTextEdit(readOnly=True)
        self.entry_source.setMaximumHeight(64)
        self.cand_box = QWidget()
        self.cand_layout = QVBoxLayout(self.cand_box)
        self.cand_layout.setAlignment(Qt.AlignTop)
        self.cand_group = QButtonGroup(self)
        self.cand_group.idClicked.connect(self.pick)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(self.cand_box)
        self.custom = QPlainTextEdit(placeholderText="或在這裡手動改寫（有內容就以這裡為準）")
        self.custom.setMaximumHeight(70)
        self.custom.textChanged.connect(self.on_custom)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.entry_info)
        rl.addWidget(self.entry_source)
        rl.addWidget(QLabel("候選譯文（點選採用）", objectName="h2"))
        rl.addWidget(scroll, 1)
        rl.addWidget(self.custom)
        split = QSplitter()
        split.addWidget(self.conflict_list)
        split.addWidget(right)
        split.setSizes([320, 860])
        self.strategy = QComboBox()
        self.strategy_btn = QPushButton("批次套用")
        self.strategy_btn.clicked.connect(self.apply_strategy)
        batch = QHBoxLayout()
        batch.addWidget(QLabel("批次決議："))
        batch.addWidget(self.strategy, 1)
        batch.addWidget(self.strategy_btn)
        conflicts = QWidget()
        cl = QVBoxLayout(conflicts)
        cl.addLayout(batch)
        cl.addWidget(split, 1)

        # 原文不符、無法對應
        self.mismatch_table = QTableWidget(0, 4)
        self.mismatch_table.setHorizontalHeaderLabels(["id", "來源", "對方譯文", "本專案原文"])
        self.mismatch_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.mismatch_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.other_text = QPlainTextEdit(readOnly=True)
        self.tabs = QTabWidget()
        self.tabs.addTab(conflicts, "衝突")
        self.tabs.addTab(self.mismatch_table, "原文不符")
        self.tabs.addTab(self.other_text, "無法對應")

        self.apply_btn = QPushButton("寫回已決議", objectName="primary", enabled=False)
        self.apply_btn.clicked.connect(self.apply)
        self.later_btn = QPushButton("存檔，稍後繼續", enabled=False)
        self.later_btn.clicked.connect(self.accept)
        close = QPushButton("關閉")
        close.clicked.connect(self.reject)
        help_btn = QPushButton("說明")
        help_btn.clicked.connect(lambda: show_help(self, "collab"))
        bottom = QHBoxLayout()
        bottom.addWidget(help_btn)
        bottom.addStretch()
        for b in (self.later_btn, self.apply_btn, close):
            bottom.addWidget(b)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("來源", objectName="h2"))
        lay.addWidget(self.source_list)
        lay.addLayout(buttons)
        lay.addWidget(self.summary)
        lay.addWidget(self.tabs, 1)
        lay.addLayout(bottom)

        path = collab.session_path(project)
        if path.exists():
            self.session = collab.MergeSession.load(path)
            self.summary.setText(f"接續上次的合併：還有 {len(self.session.conflicts)} 條衝突待決議。"
                                 "可以繼續加入新的來源再合併，未決的衝突會保留。")
            self.show_session()

    # ---- 來源 ----
    def add_source(self, src: collab.Source):
        self.sources.append(src)
        item = QListWidgetItem(f"{src.name}　{len(src.records)} 句"
                               + (f"　（{len(src.unaligned)} 個場景對不齊）" if src.unaligned else ""))
        self.source_list.addItem(item)
        self.merge_btn.setEnabled(True)

    def remove_source(self):
        r = self.source_list.currentRow()
        if r >= 0:
            self.source_list.takeItem(r)
            del self.sources[r]
            self.merge_btn.setEnabled(bool(self.sources))

    def add_project(self, path=None):
        path = path or QFileDialog.getExistingDirectory(self, "選擇組員的專案資料夾")
        if path:
            self.load(lambda: collab.from_project(Path(path)))

    def add_pack(self, path=None):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "選擇譯文包", "", "譯文包 (*.galtr);;所有檔案 (*)")
        if path:
            self.load(lambda: collab.from_translations(Path(path)))

    def add_game(self, path=None, name=None):
        path = path or QFileDialog.getExistingDirectory(self, "選擇漢化版遊戲資料夾")
        if not path:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "譯者", "這份漢化版是誰翻的？", text=Path(path).name)
            if not ok:
                return
        # 要用引擎解包抽取，可能要一段時間：背景執行
        return self.load(lambda: collab.from_game(self.project, Path(path), name or Path(path).name), background=True)

    def load(self, fn, background=False):
        if not background:
            try:
                self.add_source(fn())
            except Exception as err:
                QMessageBox.critical(self, "無法讀取來源", fail_text("讀取來源", f"{type(err).__name__}: {err}", SOURCE_HINT))
            return None
        dlg = QProgressDialog("解包並抽取漢化版遊戲的文字中…\n\n這個步驟不能中途停止。可以先關掉這個視窗，"
                              "讀完會自動加入來源清單。", "隱藏視窗", 0, 0, self)
        dlg.setWindowTitle("讀取來源")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        self.task = Task(lambda _step: fn(), self)
        self.task.done.connect(self.add_source)
        self.task.failed.connect(lambda msg: QMessageBox.critical(self, "無法讀取來源", fail_text("讀取來源", msg, SOURCE_HINT)))
        self.task.finished.connect(dlg.close)
        self.task.start()
        dlg.show()
        return self.task

    # ---- 合併 ----
    def run_merge(self):
        old = self.session
        s = collab.merge_many(self.project, self.sources)
        if old:  # 上次未決的衝突留著（同一句這次又有衝突就用新的，候選比較完整）
            ids = {c.id for c in s.conflicts}
            s.conflicts = [c for c in old.conflicts if c.id not in ids] + s.conflicts
            seen = {(m.id, m.origin) for m in s.mismatched}  # 同一來源再合併一次不要重複列
            s.mismatched = [m for m in old.mismatched if (m.id, m.origin) not in seen] + s.mismatched
            s.unknown = {**old.unknown, **s.unknown}
            s.unaligned = {**old.unaligned, **s.unaligned}
        self.session = s
        self.project.save()  # 直接採用的譯文先存起來
        self.changed = True
        self.save_session()
        counts = "、".join(f"{src.name} {len(src.records)} 句" for src in self.sources)
        self.summary.setText(
            f"來源：{counts}。\n直接採用 {s.adopted} 句（只有一份譯文或內容一致），已存檔。"
            f"衝突 {len(s.conflicts)} 句、原文不符 {len(s.mismatched)} 句、"
            f"主專案沒有的條目 {sum(map(len, s.unknown.values()))} 句、對不齊的場景 {sum(map(len, s.unaligned.values()))} 個。")
        self.sources.clear()
        self.source_list.clear()
        self.merge_btn.setEnabled(False)
        self.show_session()
        return s

    def show_session(self):
        s = self.session
        self.conflict_list.blockSignals(True)
        self.conflict_list.clear()
        for c in s.conflicts:
            self.conflict_list.addItem(self.conflict_label(c))
        self.conflict_list.blockSignals(False)
        self.tabs.setTabText(0, f"衝突（{len(s.conflicts)}）")
        self.tabs.setTabText(1, f"原文不符（{len(s.mismatched)}）")
        self.mismatch_table.setRowCount(len(s.mismatched))
        for r, m in enumerate(s.mismatched):
            e = self.by_id.get(m.id)
            for col, v in enumerate((m.id, m.origin, m.target, e.source if e else "")):
                self.mismatch_table.setItem(r, col, QTableWidgetItem(v))
        other = [f"{name}：主專案沒有這些條目（{len(ids)}）\n" + "\n".join(ids[:200])
                 for name, ids in s.unknown.items() if ids]
        other += [f"{name}：條目數對不上而略過的場景（{len(sc)}）\n" + "\n".join(sc)
                  for name, sc in s.unaligned.items() if sc]
        self.other_text.setPlainText("\n\n".join(other) or "沒有")
        self.tabs.setTabText(2, f"無法對應（{sum(map(len, s.unknown.values())) + sum(map(len, s.unaligned.values()))}）")
        names = sorted({k.translator for c in s.conflicts for k in c.candidates if k.translator})
        self.strategy.clear()
        for label, key in STRATEGIES + [(f"優先譯者：{n}", f"translator:{n}") for n in names]:
            self.strategy.addItem(label, key)
        for b in (self.apply_btn, self.later_btn, self.strategy_btn):
            b.setEnabled(bool(s.conflicts))
        if s.conflicts:
            self.conflict_list.setCurrentRow(0)
        self.refresh_count()

    def conflict_label(self, c) -> str:
        e = self.by_id.get(c.id)
        mark = "✓" if c.resolved else "○"
        return f"{mark} {c.id}　{(e.source if e else '')[:24]}"

    def refresh_count(self):
        s = self.session
        done = sum(c.resolved for c in s.conflicts)
        self.apply_btn.setText(f"寫回已決議（{done}/{len(s.conflicts)}）")

    def current(self):
        r = self.conflict_list.currentRow()
        return self.session.conflicts[r] if self.session and 0 <= r < len(self.session.conflicts) else None

    def show_conflict(self, _row=None):
        c = self.current()
        for b in self.cand_group.buttons():
            self.cand_group.removeButton(b)
        while self.cand_layout.count():
            self.cand_layout.takeAt(0).widget().deleteLater()
        if c is None:
            return
        e = self.by_id.get(c.id)
        self.entry_info.setText(f"{c.id}　·　{(e.speaker if e else '') or '旁白'}")
        self.entry_source.setPlainText(e.source if e else "")
        for i, k in enumerate(c.candidates):
            # 按鈕放來源資訊，譯文放在下面可換行、可選取的標籤（長句不會被截斷）
            b = QRadioButton(f"{k.origin}　·　{k.translator or '（未署名）'}　·　{when(k.updated)}　·　"
                             f"{STATUS_TEXT.get(k.status, k.status)}", checked=c.custom is None and c.choice == i)
            self.cand_group.addButton(b, i)
            text = QLabel(k.target, objectName="candidate", wordWrap=True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.cand_layout.addWidget(b)
            self.cand_layout.addWidget(text)
        self.custom.blockSignals(True)
        self.custom.setPlainText(c.custom or "")
        self.custom.blockSignals(False)

    def pick(self, i):
        c = self.current()
        c.choice, c.custom = i, None
        self.custom.blockSignals(True)
        self.custom.clear()
        self.custom.blockSignals(False)
        self.mark(c)

    def on_custom(self):
        c = self.current()
        if c is None:
            return
        text = self.custom.toPlainText()
        c.custom = text or None
        if text:
            self.cand_group.setExclusive(False)
            for b in self.cand_group.buttons():
                b.setChecked(False)
            self.cand_group.setExclusive(True)
        self.mark(c)

    def mark(self, c):
        self.conflict_list.currentItem().setText(self.conflict_label(c))
        self.refresh_count()

    def apply_strategy(self):
        n = self.session.resolve(self.strategy.currentData())
        for r, c in enumerate(self.session.conflicts):
            self.conflict_list.item(r).setText(self.conflict_label(c))
        self.show_conflict()
        self.refresh_count()
        QMessageBox.information(self, "批次決議", f"依「{self.strategy.currentText()}」決議了 {n} 條；"
                                "選不出唯一答案的仍待處理。")
        return n

    def apply(self):
        n = self.session.apply(self.project.entries, settings.user_name())
        self.project.save()
        self.changed = True
        self.save_session()
        self.show_session()
        QMessageBox.information(self, "寫回完成", f"已寫回 {n} 句並存檔，還有 {len(self.session.conflicts)} 條衝突待決議。")
        return n

    def save_session(self):
        if self.session is None:
            return
        path = collab.session_path(self.project)
        if self.session.conflicts or self.session.mismatched:
            self.session.save(path)
        elif path.exists():
            path.replace(path.with_name("session_done.json"))  # 處理完了，下次不再接續（不刪檔）

    def done(self, r):  # 關閉、Esc、「稍後繼續」都經過這裡
        if self.task and self.task.isRunning():  # 不卡住視窗：讀完來源再自動關
            QMessageBox.information(self, "還在讀取來源", "正在解包漢化版遊戲，這個步驟不能中途停止。\n"
                                    "讀完後會自動關閉合併視窗，已加入的來源與選擇都會保留。")
            self.task.finished.connect(lambda: self.done(r), Qt.SingleShotConnection)
            return
        self.save_session()  # 逐條的選擇也保留，下次接著做
        super().done(r)
