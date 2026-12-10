# BGI（放課後 1、2）免轉區執行：靜態分析

目的：讓漢化後的 BGI 遊戲在簡中、繁中、日文 Windows 上不靠 Locale Emulator 直接執行，
由代理 DLL 掛勾必要的 API。本文只記錄 exe 的結構與位址，供寫 DLL 的人對照；未引用任何遊戲文字。

分析對象：`Houkago.exe`、`Houkago2.exe`（x86-32，ImageBase 0x400000）。方法是 capstone 線性反組譯加匯入表對照，
**全部是靜態推論，尚未在 Windows 實機驗證**。兩作是同一版引擎，結構相同，只有位址不同（見文末對照表）。

## 結論先講

| 問題 | 結論 |
|---|---|
| 有沒有地區檢查 | **有，而且是硬擋**：WinMain 在 `CoInitialize` 後檢查「系統預設語言的主語言 == 日文」，不是就直接結束、不開視窗。 |
| GetACP 用途 | 只在 C 執行期（CRT）初始化多位元組字碼頁時用，引擎本身不看。 |
| 劇本文字怎麼變成畫面上的字 | 引擎用**寫死的 Shift-JIS 首位元組判斷**切字，不看系統字碼頁。主要繪字路徑用 `MultiByteToWideChar(932, …)` 轉 UTF-16 再 `TextOutW`，**與系統字碼頁無關**；另一條路徑用 `TextOutA` 直接送 SJIS 位元組，靠字型的 SHIFTJIS_CHARSET 解讀。 |
| 字型名稱從哪來 | exe 內寫死：日文系統用「ＭＳ ゴシック」「ＭＳ 明朝」（CP932 位元組），否則用「MS Gothic」「MS Mincho」。劇本也可登錄字型名或從封包載入字型檔，但兩作的封包裡都沒有。 |
| .arc 怎麼開 | `遊戲資料夾\` + 封包名，每次讀檔都用同一個完整路徑重新 `CreateFileA`；讀取只對照封包自己的索引做範圍檢查，**沒有檔案大小檢查，也不用檔案映射**。轉向到 `lang\zh-Hant\data01.arc` 可行。 |
| DLL 能否在繪字時把借字反查回 Unicode | **可以**。兩條路徑都會經過 `TextOutW` 或 `TextOutA`，掛勾後查 `galtl_charmap.json` 的反表即可，不必重製字型。 |

## 1. 繪字流程

### 1.1 從劇本到字元碼

劇本字串是 CP932 位元組。引擎自己的首位元組判斷（`0x81–0x9F`、`0xE0–0xFF` 為雙位元組首碼，函式見對照表「SJIS 首碼判斷」）
是寫死的，不呼叫 `IsDBCSLeadByte`，所以**切字不受系統字碼頁影響**。每個字變成一個整數碼（單位元組字為 `0x00–0xFF`，
雙位元組字為大端序，例如 `0x8140`）交給繪字函式。

### 1.2 路徑 A：字形快取（主要路徑，推定是訊息文字）

- 進入點：放課後1 `0x422BF0`（字形快取，回傳字形資料指標）。字型由 `0x422970` 以 `CreateFontA` 建立（`0x422A89`），
  呼叫者 `0x422870` 被文字視窗相關的 7 處呼叫。
- 字元碼 ≤ `0xFF` 組成 1 位元組，否則組成 2 位元組，呼叫 `MultiByteToWideChar(CodePage=932, 0, buf, n, wbuf, 1)`（`0x422C61`），
  再 `TextOutW`。**字碼頁是寫死的 932，不是 CP_ACP**，所以這條路徑在任何地區設定下都能正確轉出日文 Unicode。
- 特例：碼 `0x7F` 畫一個 U+2014；`0xEF40` 畫兩個 U+2014（破折號）；其他 ≥ `0xEF40` 的碼直接當成寬字元送 `TextOutW`（使用者自訂區）。
- 地區相關風險：只剩**字型**。字面名稱經 `CreateFontA` 送出，A 版 API 用系統 ACP 解讀名稱位元組，見 1.4。

### 1.3 路徑 B：TextOutA（劇本系統呼叫用）

- 放課後1 `0x423A30` → `0x423B20`，字型由 `CreateFontA`（`0x423B71`）建立，字元集依旗標用 `0x80`（SHIFTJIS_CHARSET）或 `0`（ANSI）。
- 碼 < `0x100` 送 1 位元組、`0x100–0xEF3F` 送 2 位元組 SJIS 給 `TextOutA`；`0x7F`、`0xEF40` 同上用 `TextOutW` 畫破折號。
- 由 `0x403370` 呼叫，上層是劇本系統呼叫分派區（`0x45BBD0`），推定是「把文字畫進圖片」之類的功能，不是一般訊息。
- 地區相關風險：`TextOutA` 依所選字型的字元集解讀位元組。字型確實以 SHIFTJIS_CHARSET 建立且系統有該字型時沒問題；
  若字型找不到而退回別的字元集，在簡繁中系統上會被當成 GBK／Big5 解讀成亂碼。

### 1.4 CreateFontA 的字元集與字面名稱

- 預設字型由 `0x44AC50` 登錄（`0x44AB40(name, -1)`）：`isJapanese()` 為真時用「ＭＳ ゴシック」「ＭＳ 明朝」，
  否則用「MS Gothic」「MS Mincho」（字串在 `0x4ABF38`、`0x4ABF2C`、`0x4ABF20`、`0x4ABF14`）。
  劇本系統呼叫 `0x457080`、`0x4570B0` 也能登錄字型名；系統呼叫 `0x4570E0`、`0x457110` 載入字型檔（見 1.5）。
  兩作解壓後的 `sysprg`、`system` 與各 data 封包裡都找不到字型名稱或 TTF/OTF，所以實際用的就是 exe 內寫死的預設。
- 字元集：`0x422580(face)` 先查已登錄字型表（`0x4BE724`）有沒有指定字元集；沒有就由 `0x422670` 用
  `EnumFontFamiliesExA(lfCharSet=0x80)` 問系統有沒有這個字型的日文字元集版本，有就用 `0x80`，
  否則 `0x422610` 再試 `0`（ANSI），最後退回 `1`（DEFAULT_CHARSET）。
- 三處 `CreateFontA`：`0x422A89`（路徑 A）、`0x423B71`（路徑 B）、`0x447C33`（介面字型，字元集 `0x80` 或 `0`）。
- **問題**：DLL 偽裝成日文系統後，引擎會選「ＭＳ ゴシック」這組 CP932 位元組。`CreateFontA`／`EnumFontFamiliesExA`
  在簡中系統用 936、繁中系統用 950 解讀它，得到亂碼字面名稱，結果找不到字型、字元集判斷也會失敗（退回 ANSI 或 DEFAULT）。

### 1.5 AddFontResourceA 載入什麼

`0x44ACC0(name, arcname)`：有封包名時從封包讀出字型資料，用 `AddFontMemResourceEx` 載入（程序私有）；
沒有封包名時用 `AddFontResourceA("遊戲資料夾\" + name)` 並廣播 `WM_FONTCHANGE`。
**兩作都沒有附字型檔，只有劇本主動要求時才會走到**，正常遊玩不會呼叫。DLL 若要讓遊戲用我們附的借字字型或 Noto 字型，
可以自己在啟動時 `AddFontResourceExW(..., FR_PRIVATE, 0)`，不必依賴這裡。

## 2. 地區檢查

- `0x44FB60(lang)` 回傳 `(GetSystemDefaultLangID() & 0x3FF) == lang`；`0x44FB80` = `isJapanese()` = `0x44FB60(0x11)`。
- **WinMain 硬擋**（放課後1 `0x4669EB`、放課後2 `0x46FC10`）：`CoInitialize` 成功後呼叫 `isJapanese()`，結果為 0 就跳到結尾回傳 0。
  非日文系統（主語言不是 0x11）會**靜默結束**，不顯示任何訊息。
- 其他約 29 處（放課後2 為 34 處）都是在日文／英文字串或對話框資源之間二選一，例如：結束確認訊息、錯誤訊息、
  `DialogBoxParamA` 用資源 `0x7C` 或 `0x71`（`0x44265D`），以及 1.4 的預設字型名稱。
- `GetACP` 只出現在 CRT 的 `_setmbcp` 初始化（`0x481037` 附近），供 CRT 的多位元組字串函式使用。引擎邏輯不讀它。
  CRT 的 `_mbs*` 函式只用在路徑處理，影響很小。
- `GetSystemDefaultLangID` 只有一個呼叫點（`0x44FB60`），**沒有** `GetUserDefaultLangID`、`GetThreadLocale`、`GetLocaleInfo`。

## 3. .arc 開檔路徑

### 3.1 找檔順序

劇本載入資源時（系統呼叫，`0x46335B` 處 → `0x449160(out, arcname, name, …)`）：

1. **先找散檔**：`0x448E10` 以 `"%s%s"` 組出 `遊戲資料夾\` + 條目名，`0x448B40` 用 `CreateFileA` 開（找不到回 1）。
   若劇本用系統呼叫 `0x4634B0` 加過搜尋子資料夾，還會依序試 `遊戲資料夾\子資料夾\條目名`（`"%s%s\%s"`，清單在 `0x4C0EB0`）。
   散檔上限 64 MB，讀進來後和封包條目走同一個解碼函式 `0x4489C0`（DSC／CompressedBG）。
2. 散檔不存在且有封包名：`"%s%s"` 組出 `遊戲資料夾\` + 封包名（例：`…\data01110.arc`），交給 `0x448C60` 從封包讀。
   條目名超過 15 字元會報錯（索引欄位 16 位元組）。
3. 封包讀不到時，改用第二個資料夾（`0x4C09C0`，推定是安裝來源或光碟）再試一次。

> 注意：靜態分析顯示遊戲資料夾根目錄放與條目同名的散檔會被優先讀取。這和先前「引擎不認散檔」的實測結論不同，
> 可能是先前測試用了子資料夾或不同檔名。需實機確認，確認前打包仍維持重建同名 .arc。

遊戲資料夾 `0x4C0AC8` 由 `GetModuleFileNameA` 取 exe 所在目錄、補 `\` 而來（`0x448200`、`0x4486B0`），是**絕對路徑**。

### 3.2 封包物件

- 封包類別的 vtable 在 `0x4A2518`；全域封包快取鏈 `0x5410E4`（`0x44D7E2` 建立）。
- `open(path)`（`0x4054C0`）：路徑先轉小寫（`0x4230C0`），與已開封包比對，相同就沿用；不同就交給鏈上下一個物件。
  第一次開時（`0x4055B0`）：`CreateFileA` → 讀 16 位元組檔頭比對 `PackFile    ` → 讀 `條目數 × 32` 位元組索引 → **立刻關檔**，只把路徑存起來。
- `read(name, …)`（`0x405820`）：在索引找條目，**每次讀取都用存下的路徑重新 `CreateFileA`**，`SetFilePointer(資料起點 + 位移)`、`ReadFile`、關檔。
  範圍檢查只比對索引記載的條目大小，**不檢查封包檔案大小**。
- `CreateFileMappingA` 兩處都用 `hFile = INVALID_HANDLE_VALUE`（分頁檔共用記憶體，`0x4667CF`、`0x46689F`），是程序間通訊用，和封包無關。
- `FindFirstFileA`（`0x449EC0`）只被劇本的檔案列舉系統呼叫使用，**引擎不靠列舉資料夾找封包**；封包名由劇本指定。

### 3.3 轉向到 lang\zh-Hant\ 的可行性

可行，注意三點：

1. **掛 `CreateFileA` 一處就夠**。檔頭讀取和每次讀資料都經過它，且路徑相同（`遊戲資料夾\dataXXXXX.arc`）。
   DLL 依「檔名是 *.arc、位於遊戲資料夾根目錄、`lang\<語言>\` 下有同名檔」決定是否轉向，啟動後決定就不要再變，
   否則同一個封包的檔頭和資料可能來自不同檔案。轉向後的 .arc 有自己的索引，大小與原檔不同也沒關係。
2. **路徑會被轉小寫**，而轉小寫函式（`0x4230C0`）用的是寫死的 SJIS 首碼判斷。遊戲資料夾路徑若含中文
   （例如 `D:\遊戲\…` 在簡中系統是 GBK 位元組），GBK／Big5 的第二位元組落在 `0x41–0x5A` 時會被誤改成小寫，
   **路徑壞掉、封包開不起來**。這和 DLL 無關，日文系統以外原本就會發生。對策（擇一）：
   - DLL 掛 `GetModuleFileNameA`，回傳 `GetShortPathNameA` 的 8.3 短路徑（全 ASCII）。短檔名在部分磁碟可能被關閉，所以要準備第二個方案。
   - 或掛 `CreateFileA`／`GetFileAttributesA` 時，把路徑中與遊戲資料夾前綴「忽略大小寫相同」的部分換回原始的遊戲資料夾路徑。
   - 最低限度：安裝說明要求遊戲放在純英數路徑。
3. 存檔、設定檔也走 `CreateFileA`（寫入模式 `0x421E00`），轉向規則只對 `.arc` 生效，不要誤轉存檔。

## 4. DLL 最少要掛的函式

| 優先 | 函式 | 為什麼 | 怎麼轉 |
|---|---|---|---|
| 必要 | `GetSystemDefaultLangID` | WinMain 硬擋 | 回傳 `0x0411`。只影響本 exe 的匯入表，不要全域改。 |
| 必要 | `CreateFontA` | 字面名稱是 CP932 位元組 | 把 `lpszFace` 以 932 轉 UTF-16，改呼叫 `CreateFontW`，其他參數照傳。若要換成我們附的字型，在這裡把字面名稱換掉（例如換成借字字型名），字元集保持 `0x80`。 |
| 必要 | `EnumFontFamiliesExA` | 引擎用它判斷字型有沒有日文字元集 | `LOGFONTA.lfFaceName` 以 932 轉成 `LOGFONTW` 呼叫 `EnumFontFamiliesExW`；回呼收到的 `ENUMLOGFONTEXW` 要轉回 A 結構（名稱以 932 轉回）再呼叫引擎的回呼 `0x423200`。這個回呼把列舉到的 `lfFaceName` 複製進呼叫者的緩衝區，所以轉回的名稱要用 932 編碼，引擎才認得是同一個字型。 |
| 必要 | `TextOutA` | 路徑 B 送 SJIS 位元組 | 以 932 解碼成 UTF-16 → 借字反查 → `TextOutW`。這樣就不依賴字型字元集。 |
| 建議 | `TextOutW` | 路徑 A 已是 UTF-16 | 借字反查後照傳。不做借字反查時可以不掛。 |
| 建議 | `CreateFileA` | 語言封包轉向；中文路徑修正 | 見 3.3。 |
| 建議 | `MessageBoxA`、`CreateWindowExA`、`SetWindowTextA`、`DialogBoxParamA` 的標題字串 | 偽裝日文後會顯示日文訊息與標題，A 版在中文系統會亂碼 | 以 932 轉 UTF-16 改呼叫 W 版。對話框資源本身是 Unicode，不受影響。 |
| 可選 | `GetModuleFileNameA` | 中文路徑問題 | 回傳 8.3 短路徑，見 3.3。 |
| 不需要 | `GetACP`、`MultiByteToWideChar` | 引擎繪字已寫死 932；其他 `MultiByteToWideChar` 呼叫用 CP_ACP 轉的是影片濾鏡名稱與檔案路徑，本來就該用系統字碼頁 | 不掛。 |
| 不需要 | `AddFontResourceA` | 正常遊玩不會呼叫 | 不掛；DLL 自己用 `AddFontResourceExW(FR_PRIVATE)` 載入附帶字型。 |

### 4.1 借字反查

`galtl_charmap.json` 是「真正的字 → 借用的 CP932 漢字」。借用字挑的是**全部原文與譯文都沒出現過**的 CP932 漢字
（`bgi_inject.build_charmap`），所以 DLL 建反表「借用字的 Unicode → 真正的字」，在 `TextOutW` 前逐字替換，不會誤換。
做法：

- 路徑 A 每次只畫一個字（`TextOutW(hdc, 0, 0, &wc, 1)`），替換一個 `WCHAR` 即可；真正的字若在 BMP 外需要兩個 `WCHAR`，要改用長度 2。
- 路徑 B 先以 932 解碼再替換。
- 字型要有真正的字的字形：Noto Sans CJK 這類大字型直接涵蓋簡繁，**不必再重製借字字型**；DLL 在 `CreateFontA` 把字面名稱換成它即可。
- 替換只換字形，不改引擎拿到的字元碼，所以斷行與字數計算維持原樣（實際字寬是否受影響待實機確認）。

這樣簡體版不必再做 UIF 或重製字型，只要隨成品附上 `galtl_charmap.json`（已在 `out_extras`，DLL 方案需改成隨遊戲交付）與字型。

## 5. 位址對照表

| 項目 | 放課後1 | 放課後2 |
|---|---|---|
| `isLang(lang)`／`isJapanese()` | `0x44FB60`／`0x44FB80` | `0x456C10`／`0x456C30` |
| WinMain 日文檢查 | `0x4669EB` | `0x46FC10` |
| 路徑 A：`MultiByteToWideChar(932)`／`TextOutW` | `0x422C61`／同函式內 | `0x425555`／`0x4255D7` |
| 路徑 B：`TextOutA`／`TextOutW` | `0x423CF1` 附近 | `0x42682B`／`0x426886` |
| `CreateFontA` | `0x422A89`、`0x423B71`、`0x447C33` | `0x425372`、`0x426681`、`0x44DF13` |
| `EnumFontFamiliesExA` | `0x422670` 內 | `0x424D2C`、`0x424D8C`、`0x424E0E`、`0x424EBD` |
| `AddFontResourceA` | `0x44ACC0` 內 | `0x4517C8` |
| `CreateFileMappingA`（hFile = -1） | `0x4667CF`、`0x46689F` | `0x46F9EF`、`0x46FABF` |
| 路徑轉小寫／SJIS 首碼判斷 | `0x4230C0`／`0x423FC0` | `0x425AC0`／`0x425A20` |
| 字串「ＭＳ ゴシック」「MS Gothic」 | `0x4ABF38`、`0x4ABF2C` | `0x4BB1B8`、`0x4BB1AC` |
| 封包檔頭 `PackFile` 字串 | `0x4AB07C` | `0x4BA08C` |

放課後2 另匯入 `GetOutlineTextMetricsA`，但線性反組譯沒找到直接呼叫，對 DLL 沒有影響。

## 待實機確認

1. 偽裝 `GetSystemDefaultLangID` 後能否進入標題畫面（預期可以）。
2. `CreateFontA` 轉 W 後字型與字元集是否正確（看訊息字型是不是 MS Gothic，而不是退回的點陣字）。
3. 路徑 A 是否確實是訊息文字的繪製路徑（在 `TextOutW` 掛勾記錄呼叫次數即可確認）。
4. 遊戲資料夾含中文時，未修正版是否真的開不了封包（驗證 3.3 第 2 點）。
5. 根目錄散檔是否會被優先讀取（3.1 的注意事項）。
