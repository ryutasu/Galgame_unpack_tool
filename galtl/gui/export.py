"""輸出精靈：輸出方式 → 譯文語言 → 字型 → 輸出位置 → 完成。

每一步只決定一件事，預設值就是建議值；不常用的選項收在「進階」裡。按「開始輸出」後由主視窗在背景打包、
（需要時）產生借字字型並複製成品，最後用 ExportDone 說明成品在哪、玩家怎麼開始玩與注意事項。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QRadioButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from galtl.tools import compat as compat_tool
from galtl.tools import zhconv

from .app import FONT_KEY, LANGS, FontPicker, font_gaps
from .i18n import tr
from .manual import show_help

STEPS = ("輸出方式", "譯文語言", "字型", "輸出位置", "完成")
MODES = {  # 代碼: (標題, 說明)
    "multi": ("免轉區・繁簡雙語", "一次做出繁體與簡體兩個啟動檔。玩家在中文 Windows 直接雙擊就能玩，不需要 Locale Emulator。"),
    "single": ("免轉區・單一語言", "只做一種中文，雙擊原版執行檔就是中文版，不需要 Locale Emulator。"),
    "normal": ("一般版", "只換掉翻譯過的檔案。玩家要用日文語系或 Locale Emulator 執行遊戲。"),
    "patch": ("只輸出補丁檔", "只輸出改過的檔案，不複製整個遊戲。給已經有遊戲、要自己覆蓋檔案的人。"),
}
SUFFIX = {"zh-Hant": "_CHT", "zh-Hans": "_CHS"}


def _text(s: str, obj: str = "") -> QLabel:
    lab = QLabel(s, objectName=obj)
    lab.setWordWrap(True)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


class Advanced(QWidget):
    """「進階 ▸」可展開的區塊。"""

    def __init__(self, *widgets):
        super().__init__()
        self.toggle = QToolButton(text="進階", checkable=True, toolButtonStyle=Qt.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.RightArrow)
        self.body = QWidget()
        inner = QVBoxLayout(self.body)
        inner.setContentsMargins(20, 0, 0, 0)
        for w in widgets:
            inner.addWidget(w)
        self.body.hide()
        self.toggle.toggled.connect(self.expand)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(self.toggle, 0, Qt.AlignLeft)
        lay.addWidget(self.body)

    def expand(self, on: bool):
        self.toggle.setChecked(on)
        self.toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)


class ExportWizard(QDialog):
    """plan() = {"mode", "src", "langs", "idiom", "fonts", "font_files", "base", "dest"}，交給 MainWindow.run_export。"""

    def __init__(self, project, compat_ok: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("輸出完整遊戲")
        self.resize(660, 540)
        self.project, self.compat_ok = project, compat_ok
        self.game = Path(project.game_dir)
        self.texts = [e.target for e in project.entries if e.target]
        self.machine = sum(e.status == "machine" for e in project.entries)
        self.base = None          # 一般版借字字型的底字型 (路徑, 0)；None = 內建思源黑體
        self.picker: FontPicker | None = None
        self.picker_langs = None
        self.dest_touched = False  # 使用者自己改過位置就不再自動帶建議名稱

        self.steps = QLabel(objectName="muted")
        self.steps.setTextFormat(Qt.RichText)
        self.title = QLabel(objectName="h2")
        self.stack = QStackedWidget()
        for build in (self.page_mode, self.page_lang, self.page_font, self.page_dest):
            self.stack.addWidget(build())

        help_btn = QPushButton("說明")
        help_btn.clicked.connect(lambda: show_help(self, "export"))
        self.back_btn = QPushButton("上一步")
        self.next_btn = QPushButton("下一步", objectName="primary", default=True)
        cancel = QPushButton("取消")
        self.back_btn.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        self.next_btn.clicked.connect(self.next)
        cancel.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(help_btn)
        bottom.addStretch()
        for b in (cancel, self.back_btn, self.next_btn):
            bottom.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addWidget(self.steps)
        lay.addWidget(self.title)
        lay.addWidget(self.stack, 1)
        lay.addLayout(bottom)
        self.go(0)

    # ---- 頁面 ----
    def page_mode(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_text("決定成品怎麼交給玩家。不確定的話用預設的建議選項就好。", "muted"))
        self.mode_group = QButtonGroup(self)
        self.mode_btns = {}
        main = ["multi", "single", "normal"] if self.compat_ok else ["normal"]
        for code in main + ["patch"]:
            title, desc = MODES[code]
            if code == main[0]:
                title = f"{title}（建議）"
            b = QRadioButton(title)
            self.mode_group.addButton(b)
            self.mode_btns[code] = b
            box = QWidget()
            col = QVBoxLayout(box)
            col.setContentsMargins(0, 4, 0, 4)
            col.addWidget(b)
            for note in [desc] + (["這個遊戲（或這個版本的工具）不支援免轉區，所以用一般版。"]
                                  if code == "normal" and not self.compat_ok else []):
                d = _text(note, "muted")
                d.setContentsMargins(24, 0, 0, 0)
                col.addWidget(d)
            if code == "patch":
                self.mode_adv = Advanced(box)
                lay.addWidget(self.mode_adv)
            else:
                lay.addWidget(box)
        self.mode_btns[main[0]].setChecked(True)
        lay.addStretch()
        return w

    def page_lang(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        guess, hant, hans = zhconv.detect(self.texts)
        current = self.project.options.get("target_lang", zhconv.HANT)
        self.detected = guess or current
        lay.addWidget(_text("這份譯文是哪一種中文？工具已依譯文用字自動判斷，通常不用改。", "muted"))
        self.src_btns = self._lang_row(lay, self.detected)
        lay.addWidget(_text(f"判斷依據：只屬繁體的字 {hant:,} 個、只屬簡體的字 {hans:,} 個。" if guess
                            else "譯文太少或繁簡用字一樣多，先用專案設定的語言。", "muted"))
        lay.addSpacing(12)
        self.out_label = _text("要輸出成哪一種中文？和譯文不同時會自動轉換，專案裡的譯文不會變。")
        lay.addWidget(self.out_label)
        self.out_btns = self._lang_row(lay, self.detected)
        self.multi_note = _text("繁簡雙語會同時輸出繁體與簡體；另一種由譯文自動轉換，專案裡的譯文不會變。")
        lay.addWidget(self.multi_note)
        self.idiom = QCheckBox("轉換時連用語一起換（例如「軟體 ↔ 软件」、「滑鼠 ↔ 鼠标」），建議勾選", checked=True)
        lay.addWidget(Advanced(self.idiom))
        lay.addStretch()
        for b in self.src_btns.values():
            b.toggled.connect(self.sync_out)
        return w

    def _lang_row(self, lay, default) -> dict:
        row = QHBoxLayout()
        group = QButtonGroup(self)
        btns = {}
        for code, name in LANGS.items():
            b = QRadioButton(name, checked=code == default)
            group.addButton(b)
            row.addWidget(b)
            btns[code] = b
        row.addStretch()
        lay.addLayout(row)
        return btns

    def sync_out(self):  # 預設輸出語言跟著譯文語言
        self.out_btns[self.src()].setChecked(True)

    def page_font(self) -> QWidget:
        w = QWidget()
        self.font_lay = lay = QVBoxLayout(w)
        self.font_intro = _text("", "muted")
        lay.addWidget(self.font_intro)
        self.picker_slot = QVBoxLayout()
        lay.addLayout(self.picker_slot)
        self.base_label = _text("", "muted")
        pick = QPushButton("改用自己的字型檔當底…")
        pick.clicked.connect(self.choose_base)
        reset = QPushButton("改回內建思源黑體")
        reset.clicked.connect(lambda: self.set_base(None))
        row = QWidget()
        r = QHBoxLayout(row)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(pick)
        r.addWidget(reset)
        r.addStretch()
        self.font_adv = Advanced(self.base_label, row)
        lay.addWidget(self.font_adv)
        lay.addStretch()
        return w

    def page_dest(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_text("選擇成品要放在哪裡。建議用一個新的空資料夾；原遊戲資料夾不會被修改。", "muted"))
        row = QHBoxLayout()
        self.dest = QLineEdit()
        self.dest.textEdited.connect(lambda _t: setattr(self, "dest_touched", True))
        self.dest.textChanged.connect(self.check_dest)
        browse = QPushButton("選擇…")
        browse.clicked.connect(self.browse)
        row.addWidget(self.dest, 1)
        row.addWidget(browse)
        lay.addLayout(row)
        self.dest_note = _text("")
        lay.addWidget(self.dest_note)
        lay.addSpacing(12)
        self.summary = _text("", "muted")
        lay.addWidget(self.summary)
        lay.addStretch()
        return w

    # ---- 狀態 ----
    def mode(self) -> str:
        return next(c for c, b in self.mode_btns.items() if b.isChecked())

    def compat(self) -> bool:
        return self.mode() in ("multi", "single")

    def src(self) -> str:
        return next(c for c, b in self.src_btns.items() if b.isChecked())

    def langs(self) -> list[str]:
        if self.mode() == "multi":
            return list(LANGS)
        return [next(c for c, b in self.out_btns.items() if b.isChecked())]

    def suggest_dest(self) -> str:
        if self.mode() == "patch":
            suffix = "_補丁"
        elif self.mode() == "multi":
            suffix = "_中文版"
        else:
            suffix = SUFFIX[self.langs()[0]]
        return str(self.game.parent / (self.game.name + suffix))

    def set_base(self, base):
        self.base = base
        self.base_label.setText(f"底字型：{Path(base[0]).name}" if base else "底字型：內建思源黑體（SIL OFL 開放授權，可隨遊戲散佈）")

    def choose_base(self):
        from galtl.tools import fontgen
        path, _ = QFileDialog.getOpenFileName(self, "選擇中文字型檔（要有譯文用到的字）", "",
                                              "字型 (*.ttf *.otf *.ttc);;所有檔案 (*)")
        if not path:
            return
        warn = fontgen.license_warning(path)
        if warn and QMessageBox.question(self, "字型授權", warn + "\n\n仍要用這個字型嗎？") != QMessageBox.Yes:
            return
        self.set_base((path, 0))

    def browse(self):
        start = self.dest.text() or str(self.game.parent)
        path = QFileDialog.getExistingDirectory(self, "選擇輸出位置（建議空資料夾）", str(Path(start).parent))
        if path:
            self.dest_touched = True
            self.dest.setText(path)

    def dest_problem(self) -> str:
        text = self.dest.text().strip()
        if not text:
            return "請選擇輸出位置。"
        dest = Path(text).resolve()
        game, proj = self.game.resolve(), Path(self.project.root).resolve()
        if dest == game or game in dest.parents:
            return "不能輸出到遊戲資料夾或它裡面。請選別的資料夾，例如遊戲資料夾旁邊的新資料夾。"
        if dest == proj or proj in dest.parents:
            return "不能輸出到專案資料夾裡（每次打包會清掉那裡的成品）。請選別的資料夾。"
        return ""

    def check_dest(self):
        problem = self.dest_problem()
        dest = Path(self.dest.text().strip() or ".")
        if problem:
            self.dest_note.setText("⚠ " + problem)
        elif dest.is_dir() and any(dest.iterdir()):
            self.dest_note.setText("⚠ 這個資料夾裡已經有檔案：同名檔案會被覆蓋，其他檔案不動（不會刪除任何檔案）。"
                                   "建議改用新的空資料夾。")
        else:
            self.dest_note.setText("會建立這個資料夾。" if not dest.exists() else "")
        if self.stack.currentIndex() == 3:
            self.next_btn.setEnabled(not problem)

    def refresh_font_page(self):
        langs = self.langs()
        if self.compat():
            self.font_intro.setText("選擇遊戲裡顯示中文用的字型。字型會放進成品，玩家不用安裝；用預設的就可以。")
            if self.picker_langs != langs:
                if self.picker:
                    self.picker.deleteLater()
                self.picker = FontPicker(langs, self.project.options.get(FONT_KEY, ""))
                self.picker_slot.addWidget(self.picker)
                self.picker_langs = langs
            self.picker.show()
            self.font_adv.hide()
        else:
            from galtl.tools import fontgen
            has_base = fontgen.bundled_font(langs[0]) is not None
            self.font_intro.setText(
                "這一步不用設定。\n\n輸出時會自動檢查遊戲原本的字型能不能顯示所有中文字；不夠的話，"
                "會用內建的思源黑體自動產生「借字字型」，放在成品的「漢化字型」資料夾並附安裝說明，"
                "玩家第一次玩之前安裝即可。" if has_base else
                "這一步通常不用設定。\n\n輸出時會自動檢查遊戲原本的字型能不能顯示所有中文字。"
                "這個版本沒有內建底字型：如果需要借字字型，請展開「進階」選一個中文字型檔。")
            if self.picker:
                self.picker.hide()
            self.font_adv.show()
            self.set_base(self.base)

    def go(self, i: int):
        i = max(0, min(i, self.stack.count() - 1))
        self.stack.setCurrentIndex(i)
        self.steps.setText("　›　".join(f"<b>{n + 1}. {tr(s)}</b>" if n == i else f"{n + 1}. {tr(s)}"
                                       for n, s in enumerate(STEPS)))
        self.title.setText(f"{i + 1}. {tr(STEPS[i])}")
        self.back_btn.setEnabled(i > 0)
        self.next_btn.setText("開始輸出" if i == self.stack.count() - 1 else "下一步")
        self.next_btn.setEnabled(True)
        if i == 1:
            multi = self.mode() == "multi"
            for b in self.out_btns.values():
                b.setVisible(not multi)
            self.out_label.setVisible(not multi)
            self.multi_note.setVisible(multi)
        elif i == 2:
            self.refresh_font_page()
        elif i == 3:
            if not self.dest_touched:
                self.dest.setText(self.suggest_dest())
            self.check_dest()
            self.summary.setText(self.summary_text())

    def summary_text(self) -> str:
        langs, src = self.langs(), self.src()
        lines = [f"輸出方式：{MODES[self.mode()][0]}", f"譯文：{LANGS[src]}"]
        lines += [f"{LANGS[x]}：由譯文自動轉換" for x in langs if x != src]
        if self.machine:
            lines.append(f"還有 {self.machine:,} 句是「機翻待校」，會照樣輸出；完成後可以再校對、重新輸出。")
        lines.append("輸出時會用最新的譯文重新製作並自動檢查，可能需要幾分鐘。")
        return "\n".join(tr(x) for x in lines)

    def next(self):
        i = self.stack.currentIndex()
        if i == 2 and self.compat() and not self.fonts_ok():
            return
        if i == self.stack.count() - 1:
            if not self.dest_problem():
                self.accept()
            return
        self.go(i + 1)

    def fonts_ok(self) -> bool:
        gaps = font_gaps(self.texts, self.picker.chosen(), self.src(), self.idiom.isChecked())
        return not gaps or QMessageBox.question(
            self, "字型缺字", "\n\n".join(gaps) + "\n\n缺的字在遊戲裡會顯示成空白方框。\n"
            "選「是」照樣用這個字型，選「否」留在這一步換字型。") == QMessageBox.Yes

    def plan(self) -> dict:
        chosen = self.picker.chosen() if self.compat() and self.picker else {}
        return {"mode": self.mode(), "src": self.src(), "langs": self.langs(), "idiom": self.idiom.isChecked(),
                "fonts": {lang: fam for lang, (fam, _p, _f) in chosen.items()},
                "font_files": {lang: files for lang, (_fam, _p, files) in chosen.items() if files},
                "base": None if self.compat() else self.base, "dest": Path(self.dest.text().strip())}


class ExportDone(QDialog):
    """5. 完成：成品在哪、玩家怎麼開始玩、注意事項。"""

    def __init__(self, dest: Path, how: str, notes: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("輸出完成")
        self.resize(600, 380)
        self.dest, self.how, self.notes = dest, how, notes
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("　›　".join(f"{n + 1}. {tr(s)}" for n, s in enumerate(STEPS[:-1]))
                             + f"　›　<b>5. {tr(STEPS[-1])}</b>", objectName="muted"))
        lay.addWidget(QLabel("輸出完成", objectName="h2"))
        lay.addWidget(_text(f"成品位置：\n{dest}"))
        lay.addSpacing(8)
        lay.addWidget(QLabel("玩家怎麼開始玩", objectName="h2"))
        lay.addWidget(_text("\n".join(tr(x) for x in how.split("\n"))))
        if notes:
            lay.addSpacing(8)
            lay.addWidget(QLabel("注意事項", objectName="h2"))
            lay.addWidget(_text("\n".join("・" + tr(n) for n in notes)))
        lay.addStretch()
        open_btn = QPushButton("開啟資料夾", objectName="primary")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest))))
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        help_btn = QPushButton("說明")
        help_btn.clicked.connect(lambda: show_help(self, "export"))
        row.addWidget(help_btn)
        row.addStretch()
        row.addWidget(open_btn)
        row.addWidget(close)
        lay.addLayout(row)


def how_to_play(mode: str, game: Path, langs: list[str], font_made: bool) -> str:
    exe = compat_tool.main_exe(game)
    name = exe.name if exe else "遊戲主程式"
    stem = exe.stem if exe else "遊戲主程式"
    if mode == "multi":
        s = (f"雙擊「{stem}{SUFFIX['zh-Hant']}.exe」是繁體中文，「{stem}{SUFFIX['zh-Hans']}.exe」是簡體中文；"
             f"原版的「{name}」照舊是日文。不需要 Locale Emulator。")
    elif mode == "single":
        s = f"雙擊「{name}」就是{LANGS[langs[0]]}，不需要 Locale Emulator。"
    elif mode == "normal":
        s = f"用 Locale Emulator（或把系統改成日文語系）執行「{name}」。"
    else:
        s = "把這個資料夾裡的檔案覆蓋到遊戲資料夾（建議先備份原檔），再照一般方式執行遊戲。"
    if font_made:
        s += "\n" + "第一次玩之前，請先安裝「漢化字型」資料夾裡的字型（裡面有安裝說明.txt）。"
    return s
