# 開發說明


**機密守則（必守）**：譯文屬機密，**絕對不可進 GitHub**；真實遊戲的原文、圖片、語音、封包同樣不進倉庫。
翻譯專案資料夾、譯文包（`.galtr`）、CSV 匯出只在使用者本機與成員之間傳遞。
測試、文件、PR 說明、截圖一律使用自製假資料。`.gitignore` 已擋下常見產物，但提交前仍請檢查 `git status`。

```
pip install -e ".[dev,gui]"
pytest
python -m galtl.gui         # 開啟漢化工作站視窗（可帶專案資料夾路徑）
```

Windows 免安裝版由 `.github/workflows/windows-release.yml` 用 PyInstaller 產生（推到 main 或手動觸發），
進入點是 `packaging/galtl_gui.py`，`YumeTrans.exe --self-test` 是打包後的冒煙測試。
引擎套件目錄下的 `config_<作品>.json` 會經 `Engine.presets()` 出現在建立專案的「遊戲設定檔」清單。

## 結構

| 路徑 | 內容 |
|---|---|
| `galtl/engine.py` | 引擎外掛介面 `Engine`（detect / unpack / extract / inject / repack / verify）與登錄表 |
| `galtl/project.py` | 翻譯專案格式：`Entry`、`Project`（`project.json` + `text/<場景>.jsonl`）、重新抽取時的 `merge` |
| `galtl/engines/` | 各引擎外掛與格式說明，見 [`galtl/engines/README.md`](../galtl/engines/README.md) |
| `galtl/gui/` | PySide6 視窗（`python -m galtl.gui`）：深色主題、開遊戲資料夾自動辨識引擎、場景清單（含進度）、原文/譯文對照表、遊戲畫面預覽（依 `Entry.meta` 的 bg/sprites/textbox 經 `Engine.resource()` 疊圖，避頭尾折行、超框標紅，可手動指定對話框底圖）、語音播放、專案設定（目標語言 `options.target_lang` = `zh-Hant`/`zh-Hans` 與引擎選項）、CSV 匯出匯入、另存備份、打包；解包/打包在背景執行緒跑。GUI 在專案資料夾另用 `work/`（引擎 work_dir）、`out/`（打包成品，每次打包會清空重建）、`preview.json`（預覽設定），三者不屬於 `galtl.project` 格式 |
| `galtl/collab.py` | 多份譯文合併 `merge_many`：來源（專案資料夾／譯文包／漢化版遊戲）、衝突決議、存檔續作 |
| `galtl/tools/mt.py` | 本機機翻：下載 llama-server 與 Sakura 7B GGUF 到 `%APPDATA%/galtl/mt`、啟動只聽 127.0.0.1 的服務、分批翻譯與檢查，結果標「機翻待校」（`machine`） |
| `galtl/settings.py` | 使用者本機設定（目前使用者名稱），不進專案檔 |
| `galtl/tools/` | 通用小工具；`fontgen.py` 借字字型產生器（`python -m galtl.tools.fontgen 字型 galtl_charmap.json -o out.ttf --family 名稱`，需 `pip install "galtl[font]"`；內建底字型從原始碼執行時要先跑 `python packaging/fetch_font.py` 下載，約 19 MB，不進倉庫；步驟見 [`galtl/engines/qlie/README.md`](../galtl/engines/qlie/README.md)） |
| `tests/` | pytest；`tests/test_engine.py` 裡的玩具引擎就是新引擎的寫法範例 |

## 寫一個引擎

繼承 `galtl.engine.Engine`、設 `name`、實作六個方法、加 `@register`。約定寫在
`galtl/engine.py` 開頭：遊戲目錄只讀、`Entry.id` 必須穩定、遊戲專屬資料走 options、
verify 要能證明「不改譯文時往返結果與原檔一致」。

## 翻譯專案格式

```
<專案>/project.json          {"engine", "format", "game_dir", "members", "options", "project_id"}
<專案>/text/<場景>.jsonl      每行一條：id, source, target, speaker, scene, status, note,
                              translator, updated, assignee, comments, meta
<專案>/.backup/<時間>/         save 前的上一版
<專案>/.merge/session.json      合併多份譯文到一半的決議進度（本機用）
```

輸出穩定：同內容必得同位元組（鍵序固定、巢狀 dict 排序、`\n` 換行）。舊專案缺的欄位讀入時用預設值。
多人協作（合併多位組員的譯文）見 [`docs/collaboration.md`](collaboration.md)；目前使用者名稱存在本機設定（`galtl.settings`）。

`Entry.meta` 的共用鍵 `voice`、`bg`、`sprites`、`textbox` 供 GUI 預覽，資源名由 `Engine.resource()` 轉成檔案；
其餘鍵由引擎自訂。`project.json` 的 `options.target_lang` 記譯文語言（`zh-Hant` / `zh-Hans`）。
`save()` 會把上一版留在 `.backup/`（至少間隔 10 分鐘一份、保留最近 5 份，不進 Git）；
`export_csv()` / `import_csv()` 以 id 對應匯出匯入譯文表（UTF-8 BOM，Excel 可開）。

status：`untranslated` → `translated` → `reviewed`；重新抽取後原文變了的條目會標 `stale`。
