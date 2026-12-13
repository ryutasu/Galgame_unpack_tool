# 放課後催眠倶楽部 第三作（QLIE）免 Locale Emulator 執行：exe 靜態分析

目標：漢化後的遊戲不靠 Locale Emulator，就能在簡中、繁中、日文 Windows 直接執行。
做法是在遊戲資料夾放一個代理 DLL（由 Windows 相容層工程師實作），本文件只分析 exe，**沒有改程式**。

分析對象是 2015 年的 32 位元 Delphi 程式：VCL 只用 A 系列 API，有內嵌 manifest。
工具是 pefile 加 capstone 的反組譯，位址以映像基底 `0x400000` 計算。
標「已確認」的是從機器碼直接讀到的事實，標「推定／待實機」的需要在 Windows 上驗證。

## 結論先講

| 問題 | 結論 |
|---|---|
| 非日文系統畫字會不會亂 | **劇本文字本身不會**：引擎自己用寫死的 CP932 規則切字，字型 charset 固定是 `SHIFTJIS_CHARSET`，GDI 依字型 charset（CP932）解碼，與系統語系無關。真正會壞的是**字型名**：它在 `CreateFontIndirectA`、`EnumFontFamiliesExA` 都照系統 ACP 轉換，名字是日文時就對不上，結果換成別的字型 |
| 字型能不能不安裝 | 可以：DLL 啟動時用 `AddFontResourceExW(..., FR_PRIVATE)` 載入，同一個行程的 `CreateFontIndirectA`、`EnumFontFamiliesExA` 都看得到（屬於 Windows 文件行為，待實機確認）。但 `fontdata.dat` 用的是 `system_fix` 清單，只收**等寬**的 SHIFTJIS 字型，見第 2 節 |
| 語系檢查 | 沒有開機語系檢查。只有一個腳本指令會把系統語言 ID 寫進變數，本作腳本沒用到 |
| 完整性檢查 | `CRCCheck=1` 會在讀檔時驗每個 16 MB 以下的檔：封包索引的 hash 欄要等於「存放位元組」的雜湊。本工具重建封包時會重算這一欄，所以會通過。沒有檢查 exe 本身或封包檔整體的機制 |
| manifest | 只宣告 Common-Controls 6.0，沒有 `activeCodePage`，也沒有 `requestedExecutionLevel` |
| 封包轉向 | 可行：封包路徑是相對路徑 `GameData\data<N>.pack`（N 為 0–31），先查是否存在再開檔。DLL 攔 `FindFirstFileA` 與 `CreateFileA` 轉到 `lang\<語言>\data<N>.pack` 即可 |
| DLL 怎麼進程式 | exe 靜態匯入 `version.dll`（只用 3 個函式，又不在 KnownDLLs），放同名代理 DLL 在 exe 旁邊最穩 |
| 借字反轉 | 可行，而且更好：引擎每次只畫**一個字**，DLL 在 `ExtTextOutA`、`GetTextExtentPoint32A` 把 1–2 位元組的 CP932 轉成 Unicode，再依借字表換回原字，改呼叫 W 版本。這樣就不需要產生借字字型，任何中文字型都能直接用 |

## 1. 畫字與量字寬

### 從腳本到 GDI 的路徑（已確認）

1. **讀劇本**：`.s` 是 CP932 位元組，引擎不轉成 Unicode。
2. **切字**：用引擎自己寫死的判斷 `IsSJISLead(c) = c in 0x81..0x9F or 0xE0..0xFF`，位在 `0x482d7c`，全程式有 33 處呼叫，含訊息排版（`0x518c4f` 起）、訊息視窗（`0x52abf9` 起）、封包庫等。
   `0x4e9938` 另有一份相同邏輯。封包檔名比對用的大寫函式 `0x4828c3` 也一樣：遇到前導位元組就跳兩格，只把 ASCII A–Z 轉大寫。
   所以**切字與檔名比對都不受系統語系影響**。
3. **字碼**：每個字轉成一個 16 位元碼 `lead<<8 | trail`，單位元組字的高位為 0，半形片假名 A1–DF 也算單位元組。
4. **字形快取**：`TSystemFontCache` 在 `0x4929xx` 以「字型參數＋字碼」查快取，沒有才去畫。
5. **畫字形**：`TSystemFont`，位在 `0x492fdc`。
   - 每次只畫一個字，把字碼還原成 1 或 2 位元組字串。
   - 自己組一個 `LOGFONT`：
     - `lfCharSet = 0x80`（SHIFTJIS_CHARSET），寫死在 `0x4930fa`。
     - `lfQuality = 3`（NONANTIALIASED）。
     - 字高 = 字級 × 超取樣倍數（1–16 倍）。引擎畫大再縮小，自己做反鋸齒。
     - `lfWeight = 400 + 粗體值`。
     - 直書時 `lfEscapement = -900`。
     - `lfFaceName` 直接用設定裡的字型名位元組，最多 32 位元組。
   - `CreateFontIndirectA`（`0x4931e7`）。
   - VCL `TCanvas.TextOut`（`0x42bb38`）→ `ExtTextOutA`（`0x42bba1`）。
6. **量字寬**：`TCanvas.TextWidth` / `TextHeight`（`0x42bc1c` / `0x42bc38`）→ `GetTextExtentPoint32A`，結果除以超取樣倍數後存進快取。

### GDI 怎麼解讀這些位元組

A 版文字函式（`ExtTextOutA`、`GetTextExtentPoint32A`）依 **DC 目前字型的 charset** 選 code page。字型實際支援 `SHIFTJIS_CHARSET` 時就用 CP932 解碼，跟系統 ACP 無關。這是 Windows NT 系列的已知行為，待實機確認。

壞掉的情況只有一種：字型對應器找不到支援 charset 128 的字型，實際採用的字型 charset 變成別的，這時解碼就跟著變。

`CreateFontIndirectA` 的 `lfFaceName` 一律用**系統 ACP** 轉成 Unicode。所以：

- 原版的 `ＭＳ ゴシック`（CP932 位元組）在 CP936/CP950 系統上會變成亂碼名稱，找不到這個字型，結果換字型。在沒裝日文補充字型的中文 Windows 上，可能找不到任何支援 JIS 的字型，文字就跟著錯。
- **字型名請只用 ASCII**（例如 `GalTL Gothic`）。
  > 現在專案預設名「GalTL 漢化字型」在非日文系統上會失效。這是**本分析最需要先處理的一點**，建議 fontgen、GUI 的預設名改 ASCII，且 QLIE 的 `font_name` 檢查也要求 ASCII。

### Delphi RTL 的多位元組判斷在非日文語系

- `SysUtils` 初始化時用 `GetThreadLocale`、`GetCPInfo(CP_ACP)` 建 `LeadBytes`（全域位元集 `0x57ef04`）。
  它只被 RTL 字串函式使用（`0x40c0b0` 到 `0x410eb4` 一帶，例如 `ExtractFilePath`、`AnsiPos` 類），**引擎的文字程式碼不用它**。
- `LeadBytes` 跟著 ACP 走，而 `GetModuleFileNameA` 等回傳的路徑也是 ACP 編碼，兩者一致，路徑處理不會壞。
- 遊戲自己的路徑都是 ASCII（`GameData\`、`DLL\Key.fkey`、`SaveData\`），不受影響。
- **不建議**讓 DLL 假造 `GetACP=932` 或 `GetThreadLocale=0x411`：RTL 會把 ACP 編碼的路徑當 SJIS 切，在 CP936 上反而出錯。
- `GetACP` 只在 System 單元初始化時呼叫一次（`0x57c080`）。`SetThreadLocale(LOCALE_USER_DEFAULT)` 是 VCL 收到 `WM_WININICHANGE` 時的標準處理（`0x45aa47`），都與遊戲邏輯無關。

### 會在非日文系統顯示亂碼的地方（不影響遊戲本體）

這些都是 VCL 視窗與系統 UI，字型是 `DEFAULT_CHARSET`，依 ACP 解碼：

- 視窗標題：`game.dat` 的 `GameTitle`、`FormCaption`，經 `CreateWindowExA`、`SetWindowTextA`。
- 錯誤訊息框：`MessageBoxA`。
- 右鍵選單：`InsertMenuItemA` 等。
- VCL 對話框的 `DrawTextA`，例如環境設定 `TIMOCONFIG`、字型設定 `TIMOFONTDIALOG`、結束確認。

DLL 要美化的話，可以把這些 A 函式的字串用 CP932 轉成 W 版本。不過要注意 `ExtTextOutA` 是 VCL 與引擎共用的，見第 5 節。

## 2. 字型名與 charset 的來源

- **charset**：引擎畫字固定用 `SHIFTJIS_CHARSET`，設定檔不能改。
- **字型名的優先順序**（推定，從讀取程式與檔案內容判斷）：
  1. `GameData\System\config.txt` 的 `Font[n].Name`（n = 0–7）。這是遊戲自己寫的使用者設定，**玩過一次就會存在**，原版內容是 `ＭＳ ゴシック`。
  2. 沒有 config.txt 時，用 data7 `misc\configdefault.txt` 的 `FontName0`–`FontName7`。本工具目前改的是這裡。
  3. `game.dat` 的 `DefaultFont`，exe 內建預設也是 `ＭＳ ゴシック`。

  所以只改 ConfigDefault，**對已存過設定的玩家無效**。DLL 在 `CreateFontIndirectA` 直接換字型名就不受影響。
- **候選字型清單**：`system\font\fontdata.dat`（在 data0.pack）規定每個字型槽的候選，本作 8 個槽都是 `system_fix`。引擎用 `EnumFontFamiliesExA`（charset = 0x80）列字型，三種清單的條件如下（已確認）：
  | 清單 | 回呼位址 | 條件 |
  |---|---|---|
  | `system` | `0x493e64` | `lfCharSet == SHIFTJIS_CHARSET`，名稱不以 `@` 開頭（排除直書字型） |
  | `system_fix` | `0x4940ac` | 再加上 `lfPitchAndFamily & FIXED_PITCH`，並排除 terminal、system、dsys、small fonts |
  | `system_pro` | `0x494300` | 再加上 `VARIABLE_PITCH` |

  比對用的是 `elfFullName`，系統用 ACP 轉出名稱，所以又是**名稱要 ASCII** 才比得到。

  以 Noto Sans CJK 為底的借字字型是**比例字型**，不會進 `system_fix` 清單。設定的字型不在清單裡時，引擎多半退回清單第一個或預設字型（推定，待實機）。可選的解法：
  1. 本工具重建 data0 時把 `fontdata.dat` 改成 `system`；
  2. fontgen 把 `post.isFixedPitch` 設 1，`OS/2 panose.bProportion` 設 9（等寬）；
  3. DLL 在 `EnumFontFamiliesExA` 的回呼補上 FIXED_PITCH。

  1 最乾淨，2 要實機確認 GDI 是否據此回報 FIXED_PITCH。
- **私有字型**：DLL 用 `AddFontResourceExW(path, FR_PRIVATE, 0)` 載入的字型，對同一行程的 `CreateFontIndirectA` 與 `EnumFontFamiliesExA` 都可見（Windows 文件行為，待實機）。條件是名稱 ASCII、宣告 JIS code page（fontgen 已設 OS/2 bit 17），且能通過上面的等寬條件。這樣**可以取代「玩家安裝字型」**。

  exe 本身沒有匯入 `AddFontResourceEx`，以前才必須安裝。
- `.of` 點陣字型（fontdata.dat 填檔名）的評估見 `galtl/engines/qlie/README.md`，維持不採用。

## 3. 語系與完整性檢查

- **語系**：
  - 沒有啟動時的語系檢查，也沒有因語系而拒絕執行的邏輯。
  - `GetSystemDefaultLangID` 與 `GetUserDefaultLangID` 只在一個腳本指令裡用到：腳本指令分派表 `0x555338` 裡的 `lng` 子指令，把主、次語言 ID 寫進 `ResultInt`。本作 data0／5／6／7 的腳本搜不到這個指令。
- **CRCCheck=1**（已確認）：
  - config.txt 讀進全域設定 `+0x15c`，再寫到封包庫的旗標（`0x580410`）。
  - 開檔時（`0x487ae0`），若檔案存放大小小於 16 MB，就以 `0x483d9c` 計算「存放位元組」（加密、壓縮後的資料）的雜湊，與索引裡的 hash 欄比對。
  - 不符時呼叫錯誤處理（`0x57ae54`），顯示 `CRCCHECKERROR` 訊息。
  - 本工具 `write_pack` 會為改過的檔重算 hash 欄，而且原版每個檔的 hash 欄都等於 `arc_hash(存放位元組)`，所以重建的封包可以通過。
  - **沒有**檢查 exe 雜湊、封包整檔大小或簽章的機制。
- **讀封包的條件**（已確認，三款 QLIE 遊戲同一套邏輯；第三作 `0x488004`、催眠実験 `0x47ef4c`、催眠遊戯 `0x488018`）：
  - 讀檔尾 0x1C 位元組：16 位元組版本字串（比對 FilePackVer1.0／2.0／3.0）、檔案數、索引偏移（從檔頭算的絕對位置）。
  - 讀檔尾 0x440 位元組：位移 0x24 起 0x100 位元組雜湊成 ArcKey；開頭 0x20 位元組用 ArcKey 解開，必須等於固定驗證字串；位移 0x20 的 u32 是 HashVer 檔名表長度，表從「檔尾 −0x440 − 長度」讀。
  - 跳到索引偏移讀「檔案數」筆索引，各檔照索引裡的偏移與大小讀，CRCCheck 見上。
  - **沒有**檢查封包總長，也沒有檢查索引結尾是否緊接 key 區，所以 v0.1.4 以前寫在資料區與索引之間的 `GALTL-PATCHED` 標記不會讓遊戲讀錯；為保險起見現在已改成旁邊放 `galtl_patched.json`，封包不加多餘位元組。
  - 本工具 `verify` 照以上條件檢查重建的封包（`pack.exe_problems`）。
- **manifest**（已確認，686 位元組）：
  - assemblyIdentity `IMOSURUME.exe`、x86。
  - 只依賴 `Microsoft.Windows.Common-Controls 6.0.0.0`。
  - 沒有 `activeCodePage`，也沒有 `requestedExecutionLevel`：一般權限執行，裝在 Program Files 時寫檔會被 UAC 虛擬化。
  - Windows 11 的 `activeCodePage` 可以指定 `Legacy` 或地區名稱，但必須改 exe 內嵌的 manifest（外部 manifest 會被內嵌的蓋過），Windows 10 也不支援，所以**不建議走這條路**。
- **CD 檢查**：`game.dat` 的 `CDCheckFile`、`RunCheckFile` 都是空的，不會擋。

## 4. 封包路徑與轉向

已確認，位在 `0x489bb0`：

- 啟動時 `0x5797a0` 以前綴 `"GameData\"` 呼叫封包管理器。管理器對 i = 0–31 組出 `"GameData\" + "data" + IntToStr(i) + ".pack"`。
- 路徑是**相對路徑**，以目前目錄為準；引擎啟動時會切到 exe 所在目錄。
- 先用 `FileExists` 檢查。這個版本的 `FileExists` 走 `FindFirstFileA`（`0x40c88b`，即 FileAge）。存在才用 `TFileStream` 開檔（RTL 的 `FileOpen` 走 `CreateFileA`），之後持續用同一個 handle `ReadFile` / `SetFilePointer`。
- `DLL\Key.fkey` 一樣是相對路徑（`0x579bb1`）。

轉向做法：DLL 攔 `FindFirstFileA`、`CreateFileA`，保險起見也攔 `GetFileAttributesA`。路徑正規化後若是 `GameData\data<N>.pack`，而且 `lang\<語言>\data<N>.pack` 存在，就改開後者，不存在就照原路徑。

- 每個封包是完整的獨立檔，不需要其他配合。
- 語言可由 DLL 依系統 UI 語言選擇，或讀 `lang\select.txt`。
- `GameData\System\config.txt`（使用者設定）也可以照樣轉向，讓各語言各有一份字型設定。不過 DLL 直接換字型名就不需要。

其他：

- `GameData\Data<N>\<檔名>` 是另一個散檔路徑，用於某類資源，在 `0x560dc0`，看起來與影片有關，不是通用覆蓋機制。
- 影片走 DirectShow，用 `MultiByteToWideChar(CP_ACP)` 轉路徑；影片在 `GameData\Movie\`，檔名是 ASCII，不受影響。

## 5. DLL 最少要接管的函式

**載入方式**：放代理 `version.dll`，轉發 `GetFileVersionInfoA`、`GetFileVersionInfoSizeA`、`VerQueryValueA` 等所有匯出到系統的 version.dll。

- exe 在啟動時就靜態載入它。
- 它不在 KnownDLLs，所以 exe 旁的同名檔優先。
- `game.dat` 也有 `DLLObject[n]`（以逗號分成兩段），疑似引擎自己的外掛載入機制。但它在 data0 裡、載入時機不明，不建議依賴。

**必要**（遊戲本體能正確顯示）：

| 函式 | 做什麼 |
|---|---|
| （DLL 啟動時）`AddFontResourceExW` | 用 `FR_PRIVATE` 載入 `lang\<語言>\` 或 `fonts\` 裡的字型 |
| `CreateFontIndirectA` | `lfCharSet == SHIFTJIS_CHARSET` 時（引擎畫字），把 `lfFaceName` 換成目標字型，改呼叫 `CreateFontIndirectW` |
| `ExtTextOutA` | DC 目前字型是引擎那顆時：CP932 轉 UTF-16，依借字表換回原字，改呼叫 `ExtTextOutW`。其他（VCL）照原樣或轉 CP932 |
| `GetTextExtentPoint32A` | 同上，量的字要和畫的一致，否則字距錯 |
| `FindFirstFileA`、`CreateFileA`（加 `GetFileAttributesA`） | 封包轉向；只做單一語言、直接覆蓋原檔時可以不要 |

**建議**（非日文系統的體驗）：

- `EnumFontFamiliesExA`：讓目標字型出現在 `system_fix` 清單，或在第 2 節的解法 1 與 2 擇一。
- `CreateWindowExA`、`SetWindowTextA`、`MessageBoxA`：標題與錯誤訊息用 CP932 轉 W。
- `DrawTextA`：VCL 對話框的文字。
- `GetTextExtentPointA`：VCL 舊路徑，`0x44c18b`。

**不要接管**：`GetACP`、`GetThreadLocale`、`GetSystemDefaultLangID`、`GetUserDefaultLangID`、`MultiByteToWideChar`（理由見第 1 節）。

### 借字表改由 DLL 反轉

可行，理由如下：

- 引擎一次只畫一個字，而且每個字都先量寬再畫，`ExtTextOutA` 與 `GetTextExtentPoint32A` 收到的永遠是單一個 CP932 字，查表 O(1)。
- 引擎的快取以 CP932 字碼為鍵，DLL 換字形不會破壞快取的一致性。
- 打包時照舊把譯文中 CP932 沒有的字換成借用字，並輸出 `galtl_charmap.json`。DLL 讀取時把方向反過來（借用字 → 原字）。
- 這樣可以不用 fontgen 產生借字字型，直接用任何中文字型，例如內建的 Noto Sans CJK，以 `FR_PRIVATE` 載入。OFL 允許隨遊戲散佈原字型。
- 同一份封包要支援繁、簡，只要譯文分兩份封包放 `lang\zh-Hant\`、`lang\zh-Hans\`，借字表各一份。

風險與待實機：

1. `FR_PRIVATE` 字型在 `EnumFontFamiliesExA` 是否列出。
2. `SHIFTJIS_CHARSET` 字型的 A 版解碼在 CP936、CP950、CP1252 上是否都用 CP932。
3. 改呼叫 `ExtTextOutW` 時字形基線與原字型不同，可能要校正 y。
4. `config.txt` 已存舊字型名時，引擎的字型槽邏輯會不會先拒絕名稱再呼叫 `CreateFontIndirectA`；若會，DLL 也要在 `EnumFontFamiliesExA` 補上這個名字。

## 附：查證方式

- 匯入表、資源、manifest：pefile。
- 反組譯：capstone 線性掃描 `.text` / `.itext`，建立 IAT thunk 的呼叫交叉參照，字串以 CP932 掃描後找立即值引用。
- 封包內設定檔（`fontdata.dat`、`game.dat`、`configdefault.txt`）用本工具的 `galtl.engines.qlie.pack` 解出閱讀，只記錄結構與鍵名。
