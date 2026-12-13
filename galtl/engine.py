"""引擎外掛介面。

一個引擎 = 一個 Engine 子類，負責一種遊戲引擎從「遊戲目錄」到「可翻譯條目」再回到
「可執行遊戲」的整條往返：

    detect(game_dir)                     -> 信心分數 0.0~1.0，0 表示不是本引擎
    unpack(game_dir, work_dir)           -> 把封包/加密腳本解到 work_dir（只讀 game_dir）
    extract(work_dir)                    -> list[Entry]，每句一條，id 必須穩定
    inject(work_dir, entries)            -> 把譯文寫回 work_dir 裡的腳本
    repack(work_dir, out_dir)            -> 產出可放進遊戲目錄的封包/補丁到 out_dir
    verify(work_dir)                     -> 往返校驗問題清單，空表示通過

約定：
- game_dir 永遠只讀；所有中間產物放 work_dir，所有成品放 out_dir。
- Entry.id 由引擎決定，同一份遊戲重複 extract 必須得到相同 id（例如「腳本名#偏移」），
  譯文合併（galtl.project.merge）靠它對齊。
- 內建引擎放 galtl/engines/<名稱>/，在該子套件的 __init__.py 匯入並 @register；
  engines() / get() / detect() 會自動匯入全部內建引擎，呼叫端不必手動 import。
- 進度：長時間的步驟呼叫 self.report("階段", 比例)，不必改方法簽名。
- 預覽：extract 時能抽到的話，在 Entry.meta 填共用鍵（見 galtl.project.Entry），並實作 resource()。
- 遊戲專屬資料（金鑰、章節表）不寫進引擎程式，走 options（對應原工具的 config_<slug>.json）。
- verify 至少要做到：不改任何譯文時 extract → inject → repack 產物與原檔一致。
"""
from __future__ import annotations

import json
import sys
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

# progress(階段文字, 完成比例 0.0~1.0；None 表示比例未知)
Progress = Callable[[str, "float | None"], None]

from .project import Entry

# repack 沒有東西可打包時的錯誤訊息（GUI 會直接顯示給使用者）
NOTHING_TO_PACK = "沒有任何譯文可以打包：請先翻譯至少一句（和原文相同的譯文不算）"


class Engine(ABC):
    name: str = ""          # 唯一識別，例如 "kirikiri"、"bgi"
    title: str = ""         # 顯示名稱，例如 "KiriKiri2 / KAG"
    # repack 輸出裡「不是遊戲檔」的路徑樣式（fnmatch，相對 out/），例如借字表、說明檔；
    # GUI「輸出完整遊戲」不會把它們放進遊戲。
    out_extras: tuple[str, ...] = ()
    # 「輸出完整遊戲」預設略過的遊戲資料夾路徑樣式（例如存檔資料夾）；專案設定 export_exclude 可覆寫。
    export_exclude: tuple[str, ...] = ()
    # 免轉區（compat/ 相容元件）：遊戲會載入的代理 DLL 名稱，空字串 = 不支援；
    # compat_ini 是這個引擎的 galtl_locale.ini 預設值 {區段: {鍵: 值}}。見 galtl/tools/compat.py。
    compat_proxy: str = ""
    compat_ini: dict[str, dict[str, str]] = {}
    compat_options: dict = {}  # 免轉區輸出需要的引擎選項（成品不是這樣打包時，輸出前代為開啟並重新打包）

    def __init__(self, options: dict[str, Any] | None = None, progress: Progress | None = None):
        self.options = options or {}
        self.progress = progress

    def report(self, stage: str, fraction: float | None = None) -> None:
        """引擎在 unpack/extract/inject/repack 裡隨時呼叫，回報進度給 GUI；沒人聽就什麼都不做。"""
        if self.progress:
            self.progress(stage, fraction)

    @classmethod
    def presets(cls) -> dict[str, dict[str, Any]]:
        """引擎內附的遊戲設定檔 {顯示名: options}，供 GUI 建立專案時選用。

        預設讀引擎套件目錄下的 config_<slug>.json：顯示名取檔內 "games"（以「、」相連），
        沒有就用 slug；整份 JSON 當 options（引擎只取自己認得的鍵）。
        """
        out = {}
        for f in sorted(Path(sys.modules[cls.__module__].__file__).parent.glob("config_*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            slug = f.stem[len("config_"):]
            out[f"{slug}（{'、'.join(data['games'])}）" if data.get("games") else slug] = data
        return out

    def resource(self, work_dir: Path, name: str) -> Path | None:
        """選用：把預覽用資源名（Entry.meta 的 bg / sprites / voice / textbox 圖）解析成檔案路徑。

        圖片須為 Qt 可讀的 PNG/JPG/BMP，語音須為 OGG/WAV，格式轉換由引擎負責（轉檔放 work_dir）。
        找不到或不支援回傳 None，GUI 就不顯示該資源。
        """
        return None

    @classmethod
    def diagnose(cls, game_dir: Path) -> list[str]:
        """選用：認不得或處理失敗時，補充給遊戲診斷的白話說明（只寫結構與檔名，不含劇本文字）。"""
        return []

    @classmethod
    @abstractmethod
    def detect(cls, game_dir: Path) -> float: ...

    @abstractmethod
    def unpack(self, game_dir: Path, work_dir: Path) -> None: ...

    @abstractmethod
    def extract(self, work_dir: Path) -> list[Entry]: ...

    @abstractmethod
    def inject(self, work_dir: Path, entries: list[Entry]) -> None: ...

    @abstractmethod
    def repack(self, work_dir: Path, out_dir: Path) -> None: ...

    @abstractmethod
    def verify(self, work_dir: Path) -> list[str]: ...


_REGISTRY: dict[str, type[Engine]] = {}


def register(cls: type[Engine]) -> type[Engine]:
    """類別裝飾器：@register 掛到全域登錄表。"""
    if not cls.name:
        raise ValueError(f"{cls.__name__} 缺少 name")
    if cls.name in _REGISTRY and _REGISTRY[cls.name] is not cls:
        raise ValueError(f"引擎名稱重複：{cls.name}")
    _REGISTRY[cls.name] = cls
    return cls


def _load_builtin() -> None:
    from . import engines as builtin  # 延遲匯入：引擎模組本身會 import 這個檔案
    builtin.load_all()


def engines() -> dict[str, type[Engine]]:
    _load_builtin()
    return dict(_REGISTRY)


def get(name: str) -> type[Engine]:
    _load_builtin()
    return _REGISTRY[name]


def detect(game_dir: Path) -> list[tuple[float, type[Engine]]]:
    """回傳所有 score > 0 的引擎，分數高的在前；GUI 取第一個並讓使用者可改選。"""
    hits = [(cls.detect(Path(game_dir)), cls) for cls in engines().values()]
    return sorted((h for h in hits if h[0] > 0), key=lambda h: -h[0])
