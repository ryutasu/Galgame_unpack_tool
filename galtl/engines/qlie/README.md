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
- 加密方式欄為 1 的是舊式（2009 年前後的作品，例如催眠実験，key 區是 `HashVer1.3`）：只用 ArcKey 與長度，
  不用 `key.fkey`，exe 也沒有遊戲金鑰。其他值（第三作、催眠遊戯為 4）走下面的 v3。
- 內容加密（v3）：檔名與長度產生種子 → 64 字狀態的 MT 亂數，狀態與 `key.fkey`、exe 遊戲金鑰 XOR；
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
| `％語音`、`【說話人】`、台詞（各一行） | 另一種寫法（例如催眠遊戯）；要設 options `name_line`、`voice_line` | `dialogue` |
| `^select,選項1,選項2…` | 選項 | 每個選項一條 `choice`；`s[0]` 這類變數參數不抽 |
| （全部說話人去重） | 名字欄 | `_names` 場景，每個名字一條，譯文套用到所有腳本 |

`name_line` / `voice_line` 是正規式，第 1 組分別是名字與語音名（內附設定檔 `config_saiminyuugi.json`）。
同一段裡，語音行、或前面沒有語音行的名字行會開始新的一句，其餘行是這句的內容；回寫時只換名字部分，`【】` 照留。

內附設定檔：`config_houkago3.json`（預設值）、`config_saiminjikken.json`（劇本目錄 `シナリオ\`）、
`config_saiminyuugi.json`（名字獨立一行的寫法）。

場景名為腳本檔名（不含 `.s`）；不同目錄有同名腳本時改用完整路徑，免得併成一個場景。
選項與名字的譯文會去掉換行（換行會把指令行拆成兩行）。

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

有借字時另寫 `out_dir/galtl_charmap.json`（實際套用的借字表；隨成品放，免轉區元件靠它把借用字畫回原字，也用來做借字字型與從成品還原譯文）。

重建的封包不加任何多餘位元組；另寫 `out_dir/galtl_patched.json`（`{"engine", "files": {"GameData/data5.pack": sha1}}`，隨遊戲交付）。`unpack` 看到清單裡的封包雜湊相符，就報錯「這是漢化後的檔案，請用原版遊戲」，免得把譯文當原文；v0.1.4 以前的成品在資料區與索引之間有 `GALTL-PATCHED` 標記，仍然認得。`collab.from_game` 從漢化版抽譯文時用 options `allow_patched` 放行。

`verify` 另照 exe 讀封包的條件檢查重建結果（見 `docs/locale-qlie.md` 第 3 節）：檔尾 key 區與原檔相同、版本與檔案數不變、索引接上 key 區、每個檔在資料區內且索引雜湊等於存放位元組的雜湊（CRCCheck）。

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

1. **方案 A：借字表＋借字字型**（已實作，建議第一版用這個）。
2. **方案 B：點陣字型 `.of`**（評估後暫不採用，見下）。
3. **方案 C：SJIS 隧道＋UIF 注入 DLL**。不佔用真實字、用一般中文字型，設計同 BGI 文件；
   需實機確認 QLIE 的繪字路徑被攔到。

### 方案 A 的完整步驟

1. 借字表：options `charmap` 預設 `"auto"`，`inject` 發現 CP932 沒有的字就自動產生
   `{原字: 借用 CP932 字}`（同 BGI）；也可自己給字典（給 `{}` 等於關閉，缺字的句子保留原文並由 `verify` 列出）。
2. 指定字型名：專案 options 加 `"font_name": "GalTL Gothic"`，**請只用英數**。遊戲把字型名的 CP932 位元組交給 Windows，
   Windows 卻用系統自己的語系解讀，中文名在中文 Windows 上會對不到字型；`verify` 遇到非英數名會警告（分析見 `docs/locale-qlie.md`）。
3. `repack`：除了含劇本的封包，還會重建：
   - 含 `misc\ConfigDefault.txt` 的封包（本作為 `data7.pack`），把 `FontName0`〜`FontName7` 改成上面的名字
     （找不到這個檔就略過，由 `verify` 提醒手動設定）；
   - 含 `system\font\fontdata.dat` 的封包（本作為 `data0.pack`），把候選清單 `system_fix` 改成 `system`：
     引擎列字型時 `system_fix` 只收等寬字型，以 Noto Sans CJK 為底的借字字型是比例字型，會被排除。
   另輸出 `galtl_charmap.json`。成品：
   ```
   out/GameData/data0.pack         字型候選清單
   out/GameData/data5.pack         劇本
   out/GameData/data7.pack         預設設定（字型名）
   out/galtl_charmap.json          借字表
   ```
4. 產生借字字型。視窗版在「輸出完整遊戲」選一般版或補丁時自動產生，預設用內建的 Noto Sans CJK（思源黑體，SIL OFL；
   繁中用 TC、簡中用 SC 字形，完整 CJK 版所以沒翻的日文也不缺字），產生的字型改了名字，符合 OFL 對修改版的規定，
   旁邊附 `OFL.txt` 與 `安裝說明.txt`。命令列：
   ```
   pip install "galtl[font]"
   python packaging/fetch_font.py   # 下載內建底字型（固定版本與雜湊）到 galtl/tools/fonts/
   python -m galtl.tools.fontgen galtl/tools/fonts/NotoSansCJK-Regular.ttc out/galtl_charmap.json --index 3 -o GalTLGothic.otf --family "GalTL Gothic"
   ```
   `--index 3` 是繁體（TC），簡體用 `--index 2`。自己選的字型若是微軟正黑體等 Windows 系統字型，授權不允許修改後散佈，不能交付。
   `--family` 必須和 `font_name` 一字不差。TTC 用 `--index` 選字型；OTF（CFF 外框）輸出請用 `.otf`。
   工具只改 cmap（借用字碼位指向原字的字形）、改家族名，並宣告支援日文字碼頁，避免遊戲以
   SHIFTJIS_CHARSET 建字型時被 Windows 換掉。底字型沒有的原字會列出來，遊戲裡會顯示成借用字。
5. 玩家端：
   - 把 `out/` 內容覆蓋到遊戲根目錄。
   - 安裝字型：對 `GalTLGothic.otf` 按右鍵 →「安裝」（或「為所有使用者安裝」），不需系統管理員權限。
     這版 exe 沒有載入私有字型的 API（未匯入 `AddFontResourceEx`），所以**必須安裝**，放在遊戲資料夾裡不會自動生效。
     交付時把專案的 `font/`（字型、`OFL.txt`、`安裝說明.txt`）放進遊戲資料夾的 `漢化字型/` 一起給。
   - 遊戲只在重設設定時讀 `ConfigDefault.txt`。**已經玩過、存過設定的**玩家，要在遊戲設定畫面
     把字型改成「GalTL Gothic」，或回復預設設定（待實機確認選單位置）。

> 待實機確認：比例字型的排版是否正常（引擎逐字量寬，推定沒問題）。

### 方案 B（點陣字型 `.of`）評估結論：暫不採用

- 好處：字型隨封包發佈，玩家不用安裝字型，也不受系統字型替換影響。
- 但本作封包裡**沒有任何 `.of` 範例**，格式沒有公開文件，GARbro 也不支援；要做得先逆向 exe 的讀取程式，
  且點陣字是固定大小，遊戲設定的字級、反鋸齒（`FontAA*`）可能失效，等於另做一套字型產生器。
- 方案 A 的「需要安裝字型」可用安裝說明或 UIF 的 Font Manager（載入不安裝的字型檔）解決，成本低很多。
- 結論：先用方案 A 出第一版；方案 B 只有在實機發現系統字型路線不可靠（例如字型被替換、排版錯亂）時才值得投入。
