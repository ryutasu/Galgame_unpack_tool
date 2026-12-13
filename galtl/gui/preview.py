"""遊戲畫面預覽：依遊戲解析度等比縮放，疊背景、立繪、對話框、姓名框，再畫原文或譯文。

資源（背景、立繪、對話框底圖）由主視窗透過 Engine.resource() 解析後交給這裡；
引擎沒提供時退回純對話框，使用者也可以手動指定一張對話框底圖與文字區域。
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from . import theme

# 沒指定預覽字型時依目標語言挑一個裝了的；字型選單本身不過濾，繁簡字型都列得出來
DEFAULT_FONTS = {
    "zh-Hant": ["Microsoft JhengHei", "Noto Sans TC", "Noto Sans CJK TC", "PingFang TC"],
    "zh-Hans": ["Microsoft YaHei", "Noto Sans SC", "Noto Sans CJK SC", "PingFang SC"],
}

NO_START = set("、。，．,.！？!?‼⁇：；:;）)］]｝}」』】〕〉》”’ー～〜…‥・"
               "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ")  # 不可在行首
NO_END = set("（(［[｛{「『【〔〈《“‘")  # 不可在行尾


def wrap(text: str, fm: QFontMetrics, width: int) -> list[str]:
    """逐字折行（CJK 沒有空白可斷），避頭尾用「追い出し」：把字往下一行推，寧可多一行也不超寬。"""
    lines = []
    for para in text.split("\n"):
        cur = ""
        for ch in para:
            if cur and fm.horizontalAdvance(cur + ch) > width:
                carry = ch
                while len(cur) > 1 and (carry[0] in NO_START or cur[-1] in NO_END):
                    cur, carry = cur[:-1], cur[-1] + carry
                lines.append(cur)
                ch, cur = carry, ""
            cur += ch
        lines.append(cur)
    return lines


class GameCanvas(QWidget):
    """所有座標都是遊戲解析度像素，paintEvent 再整體縮放到元件大小。"""
    PAD_X, PAD_Y = 32, 22

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 180)
        self.res = (1280, 720)
        self.text_rect = QRect(100, 540, 1080, 0)   # 高度由行數決定
        self.max_lines = 3
        self.text = self.speaker = ""
        self.bg: QPixmap | None = None
        self.sprites: list[tuple[QPixmap, QPoint | None]] = []  # (圖, 左上角座標；None = 自動排列)
        self.screen: tuple[int, int] | None = None   # 引擎給的解析度，優先於使用者設定
        self.box_image: QPixmap | None = None
        self.box_rect: QRect | None = None          # 引擎給的對話框位置；None = 依文字區域推算
        self.loading = False                         # 資源還在背景解碼
        self.game_font = QFont()                     # 不用 setFont：全域 QSS 會蓋掉元件字型

    def text_font(self) -> QFont:
        return self.game_font

    def lines(self) -> list[str]:
        return wrap(self.text, QFontMetrics(self.text_font()), self.text_rect.width())

    def overflow(self) -> bool:
        return len(self.lines()) > self.max_lines

    def overflows(self, text: str) -> bool:
        """text 用目前的預覽設定（字型、文字寬度、行數上限）排版後是否超出對話框；自動翻譯的檢查用。"""
        return len(wrap(text, QFontMetrics(self.text_font()), self.text_rect.width())) > self.max_lines

    def frame(self) -> tuple[QRect, QRect]:
        """(文字區域, 對話框) 的遊戲座標。"""
        ls = QFontMetrics(self.text_font()).lineSpacing()
        t = QRect(self.text_rect.x(), self.text_rect.y(), self.text_rect.width(), ls * self.max_lines)
        return t, self.box_rect or t.adjusted(-self.PAD_X, -self.PAD_Y, self.PAD_X, self.PAD_Y)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        p.fillRect(self.rect(), QColor("#0f1020"))
        rw, rh = self.screen or self.res
        s = min(self.width() / rw, self.height() / rh)
        p.translate((self.width() - rw * s) / 2, (self.height() - rh * s) / 2)
        p.scale(s, s)
        screen = QRect(0, 0, rw, rh)
        p.setClipRect(screen)

        if self.bg and not self.bg.isNull():
            p.drawPixmap(screen, self.bg)
        else:  # 沒有背景：夜空漸層，讓對話框仍有對比
            g = QLinearGradient(0, 0, 0, rh)
            g.setColorAt(0, QColor("#2b2d4a"))
            g.setColorAt(1, QColor("#17182a"))
            p.fillRect(screen, g)

        n_auto = sum(pos is None for _, pos in self.sprites)
        i = 0
        for sp, pos in self.sprites:  # 由後往前
            if sp.isNull():
                continue
            if pos is not None:  # 引擎給了座標：原尺寸畫在該位置
                p.drawPixmap(pos, sp)
                continue
            i += 1  # 沒座標：沿畫面寬度平均站位，腳底貼齊下緣
            h = int(rh * 0.92)
            w = int(sp.width() * h / max(sp.height(), 1))
            cx = rw * i / (n_auto + 1)
            p.drawPixmap(QRect(int(cx - w / 2), rh - h, w, h), sp)

        text, box = self.frame()
        if self.box_image and not self.box_image.isNull():
            p.drawPixmap(box, self.box_image)
        else:
            path = QPainterPath()
            path.addRoundedRect(QRectF(box), 18, 18)
            p.fillPath(path, QColor(22, 23, 42, 215))
            p.setPen(QPen(QColor(theme.SAKURA), 2))
            p.drawPath(path)

        f = self.text_font()
        fm = QFontMetrics(f)
        if self.speaker:
            nf = QFont(f)
            nf.setPixelSize(max(int(f.pixelSize() * 0.85), 8))
            nfm = QFontMetrics(nf)
            name = QRect(box.x() + 24, box.y() - nfm.height() - 18, nfm.horizontalAdvance(self.speaker) + 40,
                         nfm.height() + 14)
            path = QPainterPath()
            path.addRoundedRect(QRectF(name), 10, 10)
            p.fillPath(path, QColor(theme.SAKURA_DEEP))
            p.setFont(nf)
            p.setPen(Qt.white)
            p.drawText(name, Qt.AlignCenter, self.speaker)

        lines = self.lines()
        over = len(lines) > self.max_lines
        p.setFont(f)
        for i, line in enumerate(lines):
            p.setPen(QColor(theme.DANGER) if i >= self.max_lines else Qt.white)
            p.drawText(text.x(), text.y() + fm.ascent() + i * fm.lineSpacing(), line)
        if over:
            p.setPen(QPen(QColor(theme.DANGER), 2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(text.adjusted(-6, -4, 6, 4))
        if self.loading:
            p.resetTransform()
            p.setClipping(False)
            p.setFont(self.font())
            tag = QRect(10, 10, QFontMetrics(self.font()).horizontalAdvance("預覽圖載入中…") + 24, 28)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(15, 16, 32, 200))
            p.drawRoundedRect(tag, 8, 8)
            p.setPen(QColor(theme.SAKURA))
            p.drawText(tag, Qt.AlignCenter, "預覽圖載入中…")


def _spin(lo, hi, step=1, suffix=""):
    s = QSpinBox(minimum=lo, maximum=hi, singleStep=step, suffix=suffix)
    s.setButtonSymbols(QSpinBox.NoButtons)
    return s


class PreviewPanel(QWidget):
    """右側面板。設定存 <專案>/preview.json。"""
    DEFAULTS = {"font": "", "size": 30, "lines": 3, "res": [1280, 720], "text": [110, 540, 1060],
                "box_image": "", "show": "target"}
    play_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.path: Path | None = None
        self.source = self.target = ""
        self.canvas = GameCanvas()

        title = QLabel("畫面預覽", objectName="h2")
        self.show_target = QToolButton(text="譯文", checkable=True, checked=True)
        self.show_source = QToolButton(text="原文", checkable=True)
        group = QButtonGroup(self)
        group.addButton(self.show_target)
        group.addButton(self.show_source)
        self.play_btn = QToolButton(icon=theme.icon("play", theme.SAKURA), text="播放語音",
                                    toolTip="播放這句語音（Ctrl+P）", enabled=False)
        self.play_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self.show_target)
        head.addWidget(self.show_source)
        head.addSpacing(8)
        head.addWidget(self.play_btn)
        self.status = QLabel(objectName="muted")

        self.font_box = QFontComboBox()
        self.size = _spin(8, 120, suffix=" px")
        self.lines_box = _spin(1, 20, suffix=" 行")
        self.res_w, self.res_h = _spin(320, 7680, 10), _spin(240, 4320, 10)
        self.tx, self.ty, self.tw = _spin(0, 7680), _spin(0, 4320), _spin(50, 7680, 10)
        self.box_btn = QPushButton("選擇對話框底圖…")
        self.box_clear = QPushButton("清除")
        form = QFormLayout()
        form.addRow("字型", self.font_box)
        form.addRow("字級／行數", _row(self.size, self.lines_box))
        form.addRow("遊戲解析度", _row(self.res_w, QLabel("×"), self.res_h))
        form.addRow("文字區域 x／y", _row(self.tx, self.ty))
        form.addRow("文字區域寬", self.tw)
        form.addRow("對話框底圖", _row(self.box_btn, self.box_clear))
        self.layout_box = QWidget()
        self.layout_box.setLayout(form)
        self.layout_box.hide()  # 預設收起，把空間讓給預覽
        self.layout_btn = QToolButton(text="版面設定", checkable=True, toolTip="字型、解析度、文字區域")
        self.layout_btn.toggled.connect(self.layout_box.setVisible)

        # 畫布放進捲動區：「符合視窗」時跟著縮放，「原始大小」時以遊戲解析度 1:1 顯示可捲動
        self.scroll = QScrollArea(widgetResizable=True, alignment=Qt.AlignCenter, frameShape=QScrollArea.NoFrame)
        self.scroll.setWidget(self.canvas)
        self.fit_act = QAction("預覽符合視窗", self, checkable=True, checked=True,
                               toolTip="關閉時以遊戲原始解析度顯示")
        self.fit_act.setIconText("符合視窗")
        self.fit_act.toggled.connect(self.set_fit)
        self.pop_act = QAction("預覽另開視窗", self, checkable=True, shortcut="F11")
        self.pop_act.setIconText("另開視窗")
        self.pop_act.toggled.connect(self.set_popped)
        self.pop_win: QWidget | None = None
        for act in (self.fit_act, self.pop_act):
            b = QToolButton()
            b.setDefaultAction(act)
            head.addWidget(b)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.addLayout(head)
        lay.addWidget(self.scroll, 1)
        lay.addWidget(_row(self.status, self.layout_btn))
        lay.addWidget(self.layout_box)

        self.controls = (self.font_box, self.size, self.lines_box, self.res_w, self.res_h, self.tx, self.ty, self.tw)
        for w in self.controls[1:]:
            w.valueChanged.connect(self.apply)
        self.font_box.currentFontChanged.connect(lambda f: (self.settings.update(font=f.family()), self.apply()))
        group.buttonToggled.connect(lambda *_: self.apply())
        self.box_btn.clicked.connect(self.ask_box_image)
        self.box_clear.clicked.connect(lambda: self.set_box_image(""))
        self.play_btn.clicked.connect(self.play_requested)
        self.settings = dict(self.DEFAULTS)
        self.load_settings(None)

    # ---- 顯示方式 ----
    def set_fit(self, fit: bool):
        self.scroll.setWidgetResizable(fit)
        if fit:
            self.canvas.setMinimumSize(320, 180)
            self.canvas.setMaximumSize(16777215, 16777215)
        else:
            self.canvas.setFixedSize(*(self.canvas.screen or self.canvas.res))

    def set_popped(self, popped: bool):
        """把預覽搬到獨立視窗（可放到第二個螢幕、最大化）；關掉視窗就搬回來。"""
        if popped:
            self.pop_win = w = _PopWindow(self.pop_act)
            QVBoxLayout(w).addWidget(self.scroll)
            w.layout().setContentsMargins(0, 0, 0, 0)
            w.resize(1280, 760)
            w.show()
        elif self.pop_win:
            self.layout().insertWidget(1, self.scroll, 1)
            self.pop_win.hide()
            self.pop_win.deleteLater()
            self.pop_win = None

    # ---- 設定 ----
    def load_settings(self, root: Path | None):
        self.path = root / "preview.json" if root else None
        s = dict(self.DEFAULTS)
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path and self.path.exists() else {}
        except (OSError, ValueError):  # 寫到一半當掉等：用預設版面，不要擋住整個專案
            saved = {}
        s.update(saved if isinstance(saved, dict) else {})
        self.settings = s
        self.res_auto = bool(self.path) and "res" not in saved  # 沒存過解析度：第一張背景到了就照它的尺寸
        for w in self.controls:
            w.blockSignals(True)
        if s["font"]:
            self.font_box.setCurrentFont(QFont(s["font"]))
        self.size.setValue(s["size"])
        self.lines_box.setValue(s["lines"])
        self.res_w.setValue(s["res"][0])
        self.res_h.setValue(s["res"][1])
        self.tx.setValue(s["text"][0])
        self.ty.setValue(s["text"][1])
        self.tw.setValue(s["text"][2])
        (self.show_source if s["show"] == "source" else self.show_target).setChecked(True)
        for w in self.controls:
            w.blockSignals(False)
        self.set_box_image(s["box_image"], save=False)

    def ask_box_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "選擇對話框底圖", "", "圖片 (*.png *.jpg *.jpeg *.bmp)")
        if path:
            self.set_box_image(path)

    def set_box_image(self, path: str, save=True):
        self.settings["box_image"] = path
        self.manual_box = QPixmap(path) if path else None
        self.box_clear.setEnabled(bool(path))
        self.apply(save=save)

    def apply(self, *_, save=True):
        f = QFont(self.font_box.currentFont())
        f.setPixelSize(self.size.value())
        c = self.canvas
        c.game_font = f
        c.max_lines = self.lines_box.value()
        c.res = (self.res_w.value(), self.res_h.value())
        c.text_rect = QRect(self.tx.value(), self.ty.value(), self.tw.value(), 0)
        self.settings.update(size=self.size.value(), lines=c.max_lines, res=list(c.res),
                             text=[self.tx.value(), self.ty.value(), self.tw.value()],
                             show="source" if self.show_source.isChecked() else "target")
        self.refresh()
        if save and self.path:
            self.path.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")

    def set_language(self, lang: str):
        if self.settings["font"]:
            return
        installed = set(QFontDatabase.families())
        family = next((f for f in DEFAULT_FONTS.get(lang, []) if f in installed), None)
        if family:
            self.font_box.blockSignals(True)
            self.font_box.setCurrentFont(QFont(family))
            self.font_box.blockSignals(False)
            self.apply(save=False)

    # ---- 內容 ----
    def set_scene(self, source="", target="", speaker="", bg=None, sprites=(), box_image=None, box_rect=None,
                  has_voice=False, loading=False, screen=None):
        """引擎資源優先；引擎沒給對話框底圖時用使用者手動指定的。

        sprites：[(QPixmap, QPoint 或 None)]；screen：引擎給的 (寬, 高)，有就蓋過使用者的解析度。
        """
        self.source, self.target = source, target
        for box in (self.res_w, self.res_h):
            box.setEnabled(screen is None)
            box.setToolTip("由引擎提供" if screen else "")
        size = screen or ((bg.width(), bg.height()) if bg is not None and not bg.isNull() else None)
        if self.res_auto and size:  # 沒存過解析度：照引擎給的或第一張背景的尺寸換算版面
            self.adopt_resolution(*size)
        c = self.canvas
        c.speaker, c.bg, c.sprites, c.screen = speaker, bg, list(sprites), tuple(screen) if screen else None
        c.box_image = box_image or self.manual_box
        c.box_rect = box_rect
        c.loading = loading
        self.play_btn.setEnabled(has_voice)
        self.refresh()

    def adopt_resolution(self, w, h):
        """把預設版面依比例換到遊戲實際解析度，並存起來（之後不再自動改）。"""
        self.res_auto = False
        k = w / self.DEFAULTS["res"][0]
        x, y, tw = self.DEFAULTS["text"]
        for box, v in ((self.res_w, w), (self.res_h, h), (self.tx, round(x * k)),
                       (self.ty, round(h - (self.DEFAULTS["res"][1] - y) * k)), (self.tw, round(tw * k)),
                       (self.size, max(round(self.DEFAULTS["size"] * k), 8))):
            box.blockSignals(True)
            box.setValue(v)
            box.blockSignals(False)
        self.apply()

    def refresh(self):
        c = self.canvas
        c.text = self.source if self.show_source.isChecked() else (self.target or self.source)
        n, m = len(c.lines()), c.max_lines
        if n > m:
            self.status.setObjectName("danger")
            self.status.setText(f"超出對話框：{n} 行，上限 {m} 行")
        else:
            self.status.setObjectName("muted")
            self.status.setText(f"{n} 行，上限 {m} 行")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        if not self.fit_act.isChecked():
            self.set_fit(False)  # 解析度可能變了
        c.update()


class _PopWindow(QWidget):
    def __init__(self, act: QAction):
        super().__init__(None, Qt.Window)
        self.act = act
        self.setWindowTitle("畫面預覽")
        self.addAction(act)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

    def closeEvent(self, e):
        if self.act.isChecked():
            self.act.setChecked(False)  # 觸發 set_popped(False) 把畫布搬回去
        super().closeEvent(e)


def _row(*widgets) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        lay.addWidget(x, 0 if isinstance(x, QLabel) else 1)
    return w
