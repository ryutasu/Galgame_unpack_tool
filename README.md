# YumeTrans — Galgame 漢化工作站

載入遊戲 → 解包 → 對照翻譯 → 預覽 → 重新打包。Python 3.11+，Windows 為主。

## 給譯者：下載與使用（Windows，免安裝）

**下載**
1. 打開本倉庫的 [Releases](../../releases) 頁面，下載最新版的 `YumeTrans-<版本>-windows.zip`。
2. 把 zip 解壓到任意資料夾（路徑可以有中文），雙擊裡面的 `YumeTrans.exe`。
   Windows 若跳出「已保護您的電腦」，按「其他資訊 → 仍要執行」。

目前是測試版。每次合併後的最新建置也可以從 **Actions** 分頁的「Windows 版」下載（Artifacts 的 `YumeTrans-windows`，保留 7 天）。

**翻譯一款遊戲**
1. 按「開啟遊戲」，選遊戲本體所在的資料夾（有 .exe 和封包檔的那層）。工具不會改動這個資料夾。
2. 確認偵測到的引擎；若出現「遊戲設定檔」清單，選對應的作品（預覽背景、語音需要它），沒有就選「不使用」。
3. 選一個**空資料夾**當專案資料夾（建議放在文件或桌面，不要放在 Program Files）。等解包完成。
4. 左邊選場景，在中間表格點一句，在下方「譯文」框輸入：**Enter 存入並跳到下一句，Shift+Enter 換行**。
   原文可以選取複製（Ctrl+C）但不能改。右邊會即時顯示遊戲畫面上的樣子，紅字表示超出對話框。
5. 有語音的句子按 ▶ 或 Ctrl+P 試聽。改完會自動儲存，也可以按 Ctrl+S；「另存備份」可把譯文另外存一份。
6. 字太小：表格上按住 Ctrl 滾滑鼠滾輪（或 Ctrl + / Ctrl -，Ctrl+0 還原）。整個介面放大：「檢視 → 介面縮放」，重開生效。
   預覽可按「另開視窗」放到另一個螢幕或最大化；「符合視窗」關掉時以遊戲原始大小顯示。
7. 「專案設定」選譯文是繁體或簡體。

**多人分工（各自翻、交給統整者合併）**
1. 第一次開專案會請你輸入自己的名稱（之後可在「協作 → 設定我的名稱」改），每句譯文都會記下譯者與時間。
   表格「狀態」欄顯示譯者與留言數，上方可依譯者篩選；編輯框下方可以留言給組員，並顯示同場景的上一句、下一句。
2. 組員翻完一部分：「協作 → 匯出譯文包…」產生 `.galtr` 檔交給統整者（只含譯文，不含原文；仍屬機密，勿上傳公開空間）。
3. 統整者：「協作 → 合併譯文」，加入譯文包、組員的專案資料夾，或已打包的漢化版遊戲資料夾，按「開始合併」。
   - 只有一份譯文或內容一致的會直接採用並存檔。
   - 衝突會並列所有候選（來源、譯者、時間、狀態），點選採用或手動改寫；也可批次「優先已校對／最新／某位譯者」。
   - 「原文不符」（遊戲版本不同）與「無法對應」的條目另列，不會自動套用。
   - 按「寫回已決議」才會改動本專案；沒處理完可以關掉，下次打開「合併譯文」會接著做。

**打包與放回遊戲**
1. 按右上角「打包輸出」。完成後會顯示校驗結果，以及下列選擇：
   - **輸出完整遊戲…**（建議）：另選一個空資料夾，工具把整個遊戲複製過去再放入漢化檔，得到一份可直接執行、可交付的漢化版。
     原遊戲資料夾完全不動；有進度條、可取消；輸出位置不是空的會先問，且不會刪除那裡的任何檔案。
     存檔等不想複製的資料夾，可在「專案設定」加 `export_exclude`，例如 `["savedata", "*.sav"]`。
   - **只要補丁檔**：成品留在專案資料夾的 `out`，自行處理。
   - 若這次用了借字表（遊戲無法直接顯示中文時），會多一個 **產生借字字型…**：預設用 Windows 版內建的
     思源黑體（Noto Sans CJK，SIL OFL 開放授權，可交付），依譯文語言自動用繁體或簡體字形，不必自己找字型檔；
     也可以「自行選擇字型檔」，但微軟正黑體、雅黑等 Windows 系統字型的授權不允許修改後散佈，只能自己測試。
     字型存到專案資料夾的 `font/`，旁邊附 `OFL.txt`（授權全文）與 `安裝說明.txt`，並列出字型缺的字。
     「輸出完整遊戲」會把 `font/` 整個複製到輸出資料夾的 `漢化字型/`，跟著遊戲交付：遊戲只認已安裝的字型，
     玩家要先照安裝說明安裝（右鍵 →「安裝」，不需系統管理員權限）才會正確顯示中文。
     名稱會自動填入「專案設定 → 遊戲用字型名稱」，支援的引擎（QLIE、KiriKiri）再打包一次就會把遊戲字型換成它。
2. 開遊戲確認。

下次繼續翻譯時用「開啟專案」選同一個專案資料夾即可。

## 給開發者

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
| `galtl/engines/` | 各引擎。目前是原本的抽取腳本（行為未改），用法見 [`galtl/engines/README.md`](galtl/engines/README.md) |
| `galtl/gui/` | PySide6 視窗（`python -m galtl.gui`）：深色主題、開遊戲資料夾自動辨識引擎、場景清單（含進度）、原文/譯文對照表、遊戲畫面預覽（依 `Entry.meta` 的 bg/sprites/textbox 經 `Engine.resource()` 疊圖，避頭尾折行、超框標紅，可手動指定對話框底圖）、語音播放、專案設定（目標語言 `options.target_lang` = `zh-Hant`/`zh-Hans` 與引擎選項）、CSV 匯出匯入、另存備份、打包；解包/打包在背景執行緒跑。GUI 在專案資料夾另用 `work/`（引擎 work_dir）、`out/`（打包成品，每次打包會清空重建）、`preview.json`（預覽設定），三者不屬於 `galtl.project` 格式 |
| `galtl/collab.py` | 多份譯文合併 `merge_many`：來源（專案資料夾／譯文包／漢化版遊戲）、衝突決議、存檔續作 |
| `galtl/tools/mt.py` | 本機機翻：下載 llama-server 與 Sakura 7B GGUF 到 `%APPDATA%/galtl/mt`、啟動只聽 127.0.0.1 的服務、分批翻譯與檢查，結果標「機翻待校」（`machine`） |
| `galtl/settings.py` | 使用者本機設定（目前使用者名稱），不進專案檔 |
| `galtl/tools/` | 通用小工具；`fontgen.py` 借字字型產生器（`python -m galtl.tools.fontgen 字型 galtl_charmap.json -o out.ttf --family 名稱`，需 `pip install "galtl[font]"`；內建底字型從原始碼執行時要先跑 `python packaging/fetch_font.py` 下載，約 19 MB，不進倉庫；步驟見 [`galtl/engines/qlie/README.md`](galtl/engines/qlie/README.md)） |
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
多人協作（合併多位組員的譯文）見 [`docs/collaboration.md`](docs/collaboration.md)；目前使用者名稱存在本機設定（`galtl.settings`）。

`Entry.meta` 的共用鍵 `voice`、`bg`、`sprites`、`textbox` 供 GUI 預覽，資源名由 `Engine.resource()` 轉成檔案；
其餘鍵由引擎自訂。`project.json` 的 `options.target_lang` 記譯文語言（`zh-Hant` / `zh-Hans`）。
`save()` 會把上一版留在 `.backup/`（至少間隔 10 分鐘一份、保留最近 5 份，不進 Git）；
`export_csv()` / `import_csv()` 以 id 對應匯出匯入譯文表（UTF-8 BOM，Excel 可開）。

status：`untranslated` → `translated` → `reviewed`；重新抽取後原文變了的條目會標 `stale`。
