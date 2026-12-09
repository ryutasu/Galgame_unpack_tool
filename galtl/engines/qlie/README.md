# QLIE（`GameData/*.pack`，FilePackVer3.0）

純 Python、只用標準庫。封包演算法移植自 [GARbro](https://github.com/morkt/GARbro)
（`ArcFormats/Qlie/`，MIT 授權，Copyright (C) 2015-2017 by morkt）。

## 遊戲目錄長相

```
<遊戲根目錄>/
  <遊戲>.exe            內含遊戲金鑰（Delphi 表單 TFORM1 的 IconKeyImage 圖示）
  DLL/key.fkey          金鑰檔（KeyFile ver1.0）
  GameData/data0..N.pack
  GameData/System/config.txt
```

`detect` 看 `GameData/*.pack` 檔尾是否為 `FilePackVer3.0`。金鑰、封包名都在 `unpack` 自動偵測，不寫死。

## 封包格式（pack.py）

- 檔尾 0x1C：`FilePackVer3.0\0\0` + u32 檔案數 + u64 索引偏移。
- 檔尾往前 0x41C 起 0x100 位元組雜湊成 ArcKey，用來解檔名與內容。
- 索引每筆：u16 名長、加密檔名（CP932）、u64 偏移、u32 包內長、u32 原長、u32 是否壓縮、u32 加密方式、
  u32 雜湊（= 包內原始位元組的 `arc_hash`，改檔後重算）。
- 索引之後到檔尾之間是 key 區（含 `HashVer1.4` 檔名查表），只跟檔名有關，重建時原樣保留。
- 內容加密：檔名與長度產生種子 → 64 字狀態的 MT 亂數，狀態與 `key.fkey`、exe 遊戲金鑰 XOR；
  包內 `pack_keyfile_*.key` 解出後取代 `key.fkey` 給後面的檔案用。
- 壓縮：`1PC\xFF` 位元組對編碼。重建時改過的檔一律存成不壓縮（遊戲本來就讀未壓縮的項目）。
- 圖片多為 DPNG（多張 PNG 依 x/y 拼成），`dpng_to_png` 轉成一張 RGBA PNG；`abmp` 動態圖不轉。

## 腳本（engine.py）

劇本是 CP932 明文 `.s`，預設抽 `senario\` 與 `scenario\` 目錄（options `scripts` 可改）。

| 行 | 意義 | 條目 |
|---|---|---|
| `^指令,…`、`\指令,…`、`@@標籤`、`//註解` | 指令（前面可有 Tab） | 不抽 |
| `語音,說話人,台詞` | 有名字的台詞，語音 `none` 表示無 | `dialogue`，speaker 為說話人 |
| 其他非空行 | 旁白；連續幾行算一句 | `narration`，原文以換行分行 |
| `^select,選項1,選項2…` | 選項 | 每個選項一條 `choice` |
| （全部說話人去重） | 名字欄 | `_names` 場景，每個名字一條，譯文套用到所有腳本 |

Entry id 為 `<腳本路徑>#<單元序號>`（名字為 `_names#<序號>`）。回寫不改變單元數（譯文中的空行會被丟掉），
所以對已漢化、已重建封包的遊戲資料夾重新抽取，條目數、順序與 id 都和原版一致（多人合併靠這個）。

回寫規則：譯文裡的半形逗號改成全形（逗號是參數分隔）；譯文某行開頭若是 `^ \ @ //`
會被當成指令，前面自動補全形空白；`[n]`、`[rb,漢字,讀音]` 等行內標籤照留。

預覽（Entry.meta）：`bg` 取 `^bg0` / `^mbg0`，`voice` 取 `^voicedir` + 語音名，
`sprites` 依 `^chara,名字,模式,表情,臉紅,1,位置,大小,服裝` 組出立繪檔名（空參數沿用該角色上次的值，
檔案不存在時找同角色同表情的其他服裝），`^clear` / `^chara` 清掉立繪；`screen` 為 1280×720。
立繪只給名字、依 left/center/right 排序，座標交給 GUI 自動排。

## 成品放哪裡

`repack` 只重建「含有被改腳本」的封包，檔名與原檔相同，路徑相對於遊戲根目錄：

```
out_dir/GameData/data5.pack      ← 覆蓋 <遊戲根目錄>/GameData/data5.pack
```

有借字表（options `charmap`）時另寫 `out_dir/galtl_charmap.json`，供從成品還原譯文。

QLIE 只讀 GameData 下固定的封包，沒有追加補丁包或散檔覆蓋，所以採「重建同名封包」。
`verify` 檢查：腳本解析後原樣寫回一致、含腳本的封包原樣重建與原檔逐位元組一致、
重新加密寫入的腳本讀回一致，並列出無法編碼的字。

> 尚未實機驗證：`config.txt` 有 `CRCCheck=1`，遊戲執行時是否另有完整性檢查，需把成品放進遊戲試跑確認。

## 中文顯示

這版引擎（3.0）用 ANSI API 繪字（exe 匯入 `CreateFontIndirectA`、`ExtTextOutA`、`DrawTextA`），
腳本是 CP932 位元組，所以和 BGI 一樣，每個字都必須是 CP932 能表示的字，否則要改 exe 或注入 DLL。
（較新的 FilePackVer3.1 版 QLIE 檔名已是 UTF-16，引擎內部可能改用 Unicode，本作不是。）

字型相關設定：
- `data0` 的 `system\font\fontdata.dat` 宣告字型清單：`system`（日文字型）、`system_fix`（等寬）、
  `system_pro`（比例），或 **點陣字型檔（`.of`）的檔名**。
- `data7` 的 `misc\configdefault.txt` 有 `FontName0`〜`FontName7`（預設ＭＳ ゴシック），系統腳本 `misc_config.s` 也會讀寫這些鍵。

可行方案（繁簡皆可）：

1. **方案 A：借字表＋重製字型**（現在就能用）。`galtl.engines.bgi.make_charmap(entries)` 產生
   `{缺字: 借用 CP932 字}`，放進專案 options 的 `charmap`，`inject` 自動替換；
   `bgi_inject.charmap_table` 輸出給字型重製的對照表。重製的字型安裝後，把 `FontName*` 改成該字型名。
   繁體多數字在 CP932 內，缺字少；簡體缺字多但碼位（約 6,600）一般夠用。細節見
   `galtl/engines/bgi/CHINESE_DISPLAY.md`。
2. **方案 B：點陣字型 `.of`**。fontdata.dat 原生支援自訂點陣字型，推測可不安裝字型、隨封包發佈
   （仍需借字表，`.of` 格式待逆向）。
3. **方案 C：SJIS 隧道＋UIF 注入 DLL**。不佔用真實字、用一般中文字型，設計同 BGI 文件；
   需實機確認 QLIE 的繪字路徑被攔到。

建議：第一版走方案 A（譯文含缺字時 `verify` 會列出），並用實機確認字型設定的改法；長期評估 C。
