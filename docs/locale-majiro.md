# Majiro（3つの催眠）免轉區執行：靜態分析

目的：讓漢化後的 Majiro 遊戲在簡中、繁中、日文 Windows 上不靠 Locale Emulator 直接執行，並確認補丁封包的載入順序。
本文只記錄 exe 的結構與位址，供寫相容元件的人對照；未引用任何遊戲文字。

分析對象：`三つの催眠.exe`（x86-32，ImageBase 0x400000，864,256 位元組）。方法是 capstone 反組譯加匯入表對照，
**全部是靜態推論，尚未在 Windows 實機驗證**。

## 結論先講

| 問題 | 結論 |
|---|---|
| 代理 DLL | exe 靜態匯入 `WINMM.dll`（joyGetPos、timeBeginPeriod、timeGetTime），用 `winmm.dll` 代理，同 BGI。 |
| 有沒有地區檢查 | **沒找到**。`GetSystemDefaultLCID` 只出現在劇本系統呼叫 `$F66CD6EA`（`0x4041B0`，把值交給劇本），本作 33 個腳本都沒呼叫它；`GetUserDefaultLCID`、`GetACP` 只在 C 執行期（CRT）初始化用。 |
| 封包載入順序 | `update12`→…→`update1`→`update`→`fastdata12`→…→`fastdata`→`scenario12`→…→`scenario`→`data*`→`slowdata*`→`stream*`→`voice*`，找檔時由前往後、取第一個找到的。**`update.arc` 比 `scenario.arc` 先找到**，所以漢化腳本放 `update.arc` 補丁即可，不必覆蓋原封包。 |
| 封包怎麼開 | CRT `fopen(…, "rb")` → `CreateFileA`；開不到的檔名直接略過不登錄。相容元件的 `lang\<語言>\update.arc` 轉向可用。 |
| 劇本文字怎麼畫 | `TextOutA`，字型以 `CreateFontIndirectA` 建立、**字元集是 DEFAULT_CHARSET(1)**。`TextOutA` 依系統 ACP 解讀位元組，所以在簡繁中系統上 CP932 劇本會變亂碼；相容元件要把 `TextOutA`／`GetTextExtentPoint32A` 照 932 轉成 W 版（README 已列為接管項目）。 |
| 字型選單 | 設定畫面用 `EnumFontFamiliesA` 列字型，只收 SHIFTJIS_CHARSET(0x80) 的字型，再用 `SendMessageA` 塞進下拉選單。**相容元件目前沒接管 `EnumFontFamiliesA`**，見第 3 節的需求。 |

## 1. 封包登錄與搜尋（`update.arc` 優先）

- `0x42FFA0`（WinMain 一開始，`CoInitialize` 之後）依序呼叫 `0x455510(名稱, 0)` 登錄 `update12`…`update`、`fastdata12`…`fastdata`，
  接著讀 `majiro.env`。`0x430A06` 起再登錄 `scenario12`…`scenario`、`data12`…`data`、`slowdata*`、`stream*`、`voice*`。
- `0x455510`：先比對已登錄名稱（重複就不再開），再由 `0x455670` 以 `fopen(<名稱>.arc, "rb")` 開檔（失敗回傳 -1，**不登錄**），
  成功就接到鏈結串列**尾端**（`[0x5B71DC]` 尾、`[0x5B71D8]` 頭、節點 `+0x23C` 是下一個）。
- 找檔（`0x456F80` 一帶、`0x457400`、`0x4579B0`）：先用 `CreateFileA` 試散檔，失敗才從串列**頭**往後找；
  每個封包以 `bsearch`（`0x468458`，每筆 16 位元組、比較函式 `0x456E80`）用檔名的 64 位元雜湊（`0x457F40`）查索引，
  找到就回傳，否則換下一個封包。所以登錄越早越優先：`update*` 永遠先於 `scenario*`。
- 推論：
  - 補丁封包的索引**必須依雜湊（無號 64 位元）排序**。本工具沿用原封包裡同名檔的雜湊值，不必知道雜湊演算法。
  - **檔案大小必須剛好等於最後一個檔的結尾**（見第 1.1 節）。v0.1.4 在補丁檔尾多附了 `GALTL-PATCHED\0`，
    遊戲因此報「ファイル[update]が破損しています」；現在補丁不加任何東西，改在旁邊放 `galtl_patched.json` 記成品雜湊。
  - 遊戲若已有官方 `update.arc`，本工具輸出 `update1.arc`（更高編號先登錄）。
  - 散檔也會被 `CreateFileA` 先試，但實際組出的路徑未追，**未確認**散檔能否覆蓋封包內的同名檔，所以不採用。

### 1.1 開封包時的檢查（「ファイル[%s]が破損しています。再インストールしてください」）

訊息字串在 `0x4B3860`，只有 `0x455D07` 用到（`0x450C30` 顯示對話框後 `exit(-1)`）。`0x455670` 開封包時，下列任何一步失敗就跳到那裡：

1. `fread` 表頭 0x1C 位元組；魔數必須是 `MajiroArcV1.000`／`V2.000`／`V3.000` 之一（`0x455775`、`0x455873`、`0x45590D`）。
2. V3：`fread` 16×檔數的索引（`0x455944`）。
3. 取所有檔的 `偏移＋大小` 的最大值 `end`（`0x45596C`～`0x45597D`），`fseek(end − 1)`（`0x455984`）後 `fread` 1 位元組必須成功（`0x4559A0`）。
4. **再 `fread` 1 位元組必須失敗**（`0x455CA0`，回傳 1 就算損壞）：檔案必須剛好在 `end` 結束。

表頭的檔名區偏移、資料區偏移這裡不檢查；檔名雜湊之後找檔時用二分搜尋，索引要依無號 64 位元雜湊排序，否則找不到檔（不會報損壞）。
`galtl/engines/majiro/arc.py` 的 `exe_problem()` 照這幾條檢查，`verify` 會對補丁封包跑一次；`tests/test_majiro.py` 的 `exe_opens()` 是逐步照抄的斷言。

## 2. 繪字與字型

- 訊息字型：`0x41AE21`～`0x41AEC0` 填 `LOGFONTA`（`0x4C8FD0`）：字重 400、`lfCharSet = 1`（DEFAULT_CHARSET）、
  `lfQuality = 3`（NONANTIALIASED）、字面名稱從參數複製，然後 `CreateFontIndirectA`。
- 預設字面名稱「ＭＳ ゴシック」（CP932 位元組，`0x4AD2C0`），在 `0x41A612`、`0x41A6A9`、`0x41A789`、`0x41A829`、`0x41AA1C`、
  `0x41AF9C`、`0x41FA97` 被參照。名稱經 `CreateFontIndirectA` 送出，A 版 API 依系統 ACP 解讀；相容元件的 `[fonts]` 替換照 932 解讀即可對上。
- 其他 `CreateFontIndirectA`：`0x435A53`、`0x435C40`、`0x438E9F`、`0x4439D4`、`0x445228`（設定畫面與對話框預覽）。
- 畫字：`TextOutA` 12 處（主要在 `0x41B219`、`0x41B246`、`0x41B490`～`0x41B500`、`0x438FDC`～`0x439018`、`0x443A13`、`0x445267`），
  `GetTextExtentPoint32A` 3 處（`0x41ACC8`、`0x41FC7B`、`0x438F80`）。沒有匯入 `IsDBCSLeadByte`／`CharNextA`，切字是 exe 自己做的。
- `AddFontResourceA`（`0x41A5B6`）：劇本可以載入字型檔（本作沒用到）。
- 借字：`TextOutA` 收到的是借用字的 CP932 位元組，相容元件畫字時依 `galtl_charmap.json` 反查回真正的字（同 BGI、QLIE）。

## 3. 給相容元件的需求：`EnumFontFamiliesA`

- 呼叫點 `0x443973`、`0x4450FE`（兩個設定畫面），`EnumFontFamiliesA(hdc, NULL, 0x443CA0, 下拉選單)`，列出所有字型家族。
- 回呼 `0x443CA0`：只收 `lfCharSet == 0x80`（SHIFTJIS_CHARSET）且名稱不以 `@` 開頭的字型；在某個條件（`0x461520`）下排除「メイリオ」；
  其餘用 `SendMessageA(CB_INSERTSTRING=0x14A)` 以 A 版字串塞進下拉選單，之後選中的名稱會交給 `CreateFontIndirectA`。
- 在簡繁中 Windows 上的問題：
  1. 字型名稱以系統 ACP（GBK／Big5）回報，存進設定後再經相容元件以 932 解讀，名稱對不上。
  2. 隨附的私有字型（GalTL Rounded 等）多半不以 SHIFTJIS_CHARSET 回報，會被回呼濾掉；選單可能是空的。
- 建議做法（比照 README 對 `EnumFontFamiliesExA` 的處理）：改呼叫 `EnumFontFamiliesW`，名稱轉成 932 位元組後交給遊戲的回呼；
  `[fonts]` 裡的替換字型以 `lfCharSet = 0x80` 回報、名稱用遊戲原本要求的名稱（例如「ＭＳ ゴシック」），讓設定畫面選得到、選了也對得上。
  `SendMessageA` 的 `CB_INSERTSTRING`／`CB_ADDSTRING` 也要照 932 轉成 W 版，下拉選單裡的日文名稱才不會亂碼。

## 4. 其他 A 版 API（相容元件 README 已接管的不再細列）

- 檔案：`CreateFileA`、`FindFirstFileA`/`FindNextFileA`、`CreateDirectoryA`、`DeleteFileA`、`CopyFileA`、`GetFullPathNameA`、
  `Get/SetCurrentDirectoryA`、`GetModuleFileNameA`、`LoadLibraryA`。
- 視窗：`CreateWindowExA`、`SetWindowTextA`、`MessageBoxA`、`SetDlgItemTextA`、`DialogBoxParamA`、`CreateDialogParamA`、
  `SendDlgItemMessageA`（29 處，設定對話框）、`LoadStringA`。
- 存檔：`savedata\`（`majiro_%04d.sav`、`majiro_quick%d.sav`、`majiro_last.sav`、`majiro_system.mss`、`majiro_readmark.mss`、
  `fc_*.fcd`），引擎設定 `compat_ini = {"save": {"dirs": "savedata"}}`。

## 待實機確認

1. 只放 `update.arc`（不動 `scenario.arc`）時，遊戲讀的是漢化腳本。
2. 日文 Windows 上不靠相容元件，借字字型或原字型都能正常顯示；簡繁中 Windows 上掛相容元件後訊息文字不亂碼。
3. 設定畫面的字型選單（接管 `EnumFontFamiliesA` 前後）。
