# galtl — Galgame 漢化工作站

載入遊戲 → 解包 → 對照翻譯 → 預覽 → 重新打包。Python 3.11+，Windows 為主。

```
pip install -e ".[dev,gui]"
pytest
python -m galtl.gui         # 開啟漢化工作站視窗（可帶專案資料夾路徑）
```

## 結構

| 路徑 | 內容 |
|---|---|
| `galtl/engine.py` | 引擎外掛介面 `Engine`（detect / unpack / extract / inject / repack / verify）與登錄表 |
| `galtl/project.py` | 翻譯專案格式：`Entry`、`Project`（`project.json` + `text/<場景>.jsonl`）、重新抽取時的 `merge` |
| `galtl/engines/` | 各引擎。目前是原本的抽取腳本（行為未改），用法見 [`galtl/engines/README.md`](galtl/engines/README.md) |
| `galtl/gui/` | PySide6 視窗（`python -m galtl.gui`）：深色主題、開遊戲資料夾自動辨識引擎、場景清單（含進度）、原文/譯文對照表、遊戲畫面預覽（依 `Entry.meta` 的 bg/sprites/textbox 經 `Engine.resource()` 疊圖，避頭尾折行、超框標紅，可手動指定對話框底圖）、語音播放、專案設定（目標語言 `options.target_lang` = `zh-Hant`/`zh-Hans` 與引擎選項）、CSV 匯出匯入、另存備份、打包；解包/打包在背景執行緒跑。GUI 在專案資料夾另用 `work/`（引擎 work_dir）、`out/`（打包成品，每次打包會清空重建）、`preview.json`（預覽設定），三者不屬於 `galtl.project` 格式 |
| `galtl/tools/` | 通用小工具 |
| `tests/` | pytest；`tests/test_engine.py` 裡的玩具引擎就是新引擎的寫法範例 |

## 寫一個引擎

繼承 `galtl.engine.Engine`、設 `name`、實作六個方法、加 `@register`。約定寫在
`galtl/engine.py` 開頭：遊戲目錄只讀、`Entry.id` 必須穩定、遊戲專屬資料走 options、
verify 要能證明「不改譯文時往返結果與原檔一致」。

## 翻譯專案格式

```
<專案>/project.json          {"format": 1, "engine": "bgi", "game_dir": "...", "options": {...}}
<專案>/text/<場景>.jsonl      每行一條：id, source, target, speaker, scene, status, note, meta
<專案>/.backup/<時間>/         save 前的上一版
```

`Entry.meta` 的共用鍵 `voice`、`bg`、`sprites`、`textbox` 供 GUI 預覽，資源名由 `Engine.resource()` 轉成檔案；
其餘鍵由引擎自訂。`project.json` 的 `options.target_lang` 記譯文語言（`zh-Hant` / `zh-Hans`）。
`save()` 會把上一版留在 `.backup/`（至少間隔 10 分鐘一份、保留最近 5 份，不進 Git）；
`export_csv()` / `import_csv()` 以 id 對應匯出匯入譯文表（UTF-8 BOM，Excel 可開）。

status：`untranslated` → `translated` → `reviewed`；重新抽取後原文變了的條目會標 `stale`。
