# 免轉區相容元件（galtl_locale）

讓只認日文系統語系的老遊戲，在繁中、簡中、英文等 Windows 上直接執行，不需要 Locale Emulator；
同時讓同一個遊戲資料夾並存多種語言。原版 exe 與原版封包都不修改。全部是自己用 Windows API 寫的，
不含任何第三方轉區工具的程式碼。

> 目前是原型：已在 CI（英文語系 Windows）用自製 ANSI 測試程式驗證，**還沒在真實遊戲上跑過**。
> 第一個目標是 BGI（放課後 1）。

## 原理

1. **代理 DLL 自動載入**：元件取名 `winmm.dll` 放在遊戲資料夾。四款測試遊戲（BGI、QLIE、KiriKiri）都會載入
   winmm.dll，Windows 會先找到遊戲資料夾裡這一份。它所有的匯出原樣轉送給 `SysWOW64\winmm.dll`
   （`gen_proxy.py` 依系統 DLL 產生轉送表），所以遊戲的音效計時等功能照常運作。也可以改用 `version.dll`
   版本（QLIE、KiriKiri 會載入）。
2. **改寫匯入表（IAT）**：載入時把遊戲 exe（以及之後從遊戲資料夾載入的外掛 DLL）匯入的 A 系列函式換成
   自己的版本；`GetProcAddress` 動態取得的也會換。
3. 接管內容：

| 類別 | 函式 | 做法 |
|---|---|---|
| 語系查詢 | GetACP、GetOEMCP、GetCPInfo、IsDBCSLeadByte、MultiByteToWideChar、WideCharToMultiByte、Get*DefaultLangID/LCID、GetThreadLocale、GetLocaleInfoA、CharNextA | 一律回報日文（932 / 0x0411） |
| 檔案 | CreateFileA、FindFirstFileA/FindNextFileA、GetFileAttributesA、CreateDirectoryA、DeleteFileA、SetFileAttributesA、MoveFileA、CopyFileA、Get/SetCurrentDirectoryA、GetModuleFileNameA、GetFullPathNameA、LoadLibrary* | 檔名用 932 轉成 Unicode 再呼叫 W 版；讀檔時套用語言轉向；回傳路徑若含 932 表示不了的字（例如簡體資料夾名）改給 8.3 短路徑 |
| 字型 | CreateFontA、CreateFontIndirectA、EnumFontFamiliesExA、EnumFontsA、EnumFontFamiliesA、AddFontResourceA、RemoveFontResourceA | 字型名稱用 932 解讀並依 `[fonts]` 替換；`fonts\` 內的字型以 FR_PRIVATE 載入，玩家不必安裝；列舉時回報原本要求的名稱，遊戲的字型檢查照樣通過。EnumFontFamiliesA 列全部時每個家族回報一次，`[fonts]` 的原名與替換字型以 SHIFTJIS_CHARSET 回報（Majiro 設定畫面只收日文字型） |
| 畫字 | TextOutA、TextOutW（只做借字反查）、ExtTextOutA、DrawTextA、GetTextExtentPoint(32)A、GetGlyphOutlineA | 改走 W 版並依借字表把借用字換回真正的字（簡體字不再需要借字字型） |
| 視窗 | CreateWindowExA、SetWindowTextA、SetDlgItemTextA、MessageBoxA | 標題與訊息用 932 解讀後以 Unicode 設定 |
| 下拉選單 | SendMessageA、SendDlgItemMessageA（只處理 ComboBox 的 CB_ADDSTRING/INSERTSTRING/FINDSTRING(EXACT)/SELECTSTRING/GETLBTEXT(LEN)） | 字串用 932 轉成 Unicode 送進選單，取回時轉回 932，選單顯示日文、遊戲拿回的名稱不變；其他訊息原樣轉送。QLIE 用 skip 關掉 |

## 遊戲資料夾配置

```
遊戲資料夾/
  Houkago.exe            原版，不改（直接雙擊就是日文）
  （原版封包）            不改
  winmm.dll              相容元件
  galtl_locale.ini       設定（UTF-16LE，含 BOM）
  Houkago_CHT.exe        galtl_launcher.exe 的複本：檔名後綴決定語言（工具不再放 _JP，後綴仍認得）
  Houkago_CHS.exe
  fonts/                 隨附字型與授權文件（私有載入）
  lang/
    zh-Hant/             繁中：與原版同名的封包（例如 data01990.arc）、galtl_charmap.json
    zh-Hans/             簡中
```

讀檔時，若 `lang\<語言>\<相對路徑>` 存在就改讀它，否則讀原版；寫檔不轉向。
`[save] dirs=` 列出的存檔資料夾例外：有語言時讀寫都轉到 `<存檔資料夾>\<語言>\`（BGI 的存檔是 `UserData\*.sud`），
所以同一份遊戲的繁中、簡中、日文存檔互不覆蓋；沒經過啟動檔、ini 也沒設語言時維持原位置。
語言取自環境變數 `GALTL_LANG`（啟動檔會設），沒有就用 ini 的 `lang`。後綴對照：`_JP`→`ja`、`_CHT`→`zh-Hant`、
`_CHS`→`zh-Hans`，其他後綴原樣當語言資料夾名稱。

## galtl_locale.ini

```ini
[locale]
codepage=932          ; 遊戲原本假設的編碼；0 = 一律照系統 ACP
lcid=1041             ; 回報的語系（0x0411 日文）
lang=zh-Hant          ; 沒經過啟動檔時的預設語言；留空 = 不轉向
skip=                 ; 不接管的函式，逗號分隔（QLIE 的設定見下方「各引擎」）
path_codepage=932     ; 路徑用的編碼（預設同 codepage）；0 = 系統 ACP
remember_w2a=0        ; 1 = 記下 WideCharToMultiByte 轉不出的字串，標題／選單／訊息框／DrawTextA／字型名收到完全相同的位元組時改用原本的 Unicode（KiriKiri）
redirect_w=0          ; 1 = CreateFileW／FindFirstFileW／GetFileAttributesW 也依語言轉向（KiriKiri 的 patch.xp3）
log=0                 ; 1 = 在遊戲資料夾寫 galtl_locale.log（接管、轉向、字型載入紀錄）

font_weight=-1        ; 強制字重（400 一般、500 中等、700 粗體）；-1 = 照遊戲要求。字型檔沒有該字重時 Windows 只會模擬粗體
font_quality=-1       ; 強制平滑方式（3 不平滑、4 灰階、5 ClearType）；-1 = 照遊戲要求

[fonts]
ＭＳ ゴシック=Noto Sans CJK TC   ; 遊戲要求的字型 = 實際使用的字型
*=Noto Sans CJK TC              ; 其他所有字型（可省略）

[fonts.zh-Hans]                 ; 有這個語言的區段時優先使用（各語言用各自的字型）
*=GalTL Rounded SC

[fonts.ja]
?=GalTL Rounded J               ; 原本要求的字型這台電腦沒有時才換（日文版盡量比照原版）

[save]
dirs=UserData         ; 存檔資料夾（逗號分隔）。有語言時讀寫都轉到 UserData\<語言>\，各語言存檔互不覆蓋

[launcher]
exe=Houkago.exe       ; 啟動檔要啟動的原版執行檔
```

借字表 `galtl_charmap.json` 就是 BGI 打包時已經輸出的那一份（`{"真正的字": "借用字"}`），放在 `lang\<語言>\`
或遊戲資料夾。

## 各引擎

引擎類別的 `compat_proxy`（代理 DLL 名）與 `compat_ini`（寫進 ini 的預設值）決定接管方式。

- **BGI**（放課後 1、2）：`winmm.dll`；全部接管，`[save] dirs=UserData`。
- **QLIE**（第三作，分析見 `docs/locale-qlie.md`）：`version.dll`。Delphi RTL 依系統 ACP 切路徑，
  所以 `skip=` 關掉碼頁與語系相關的接管（GetACP、MultiByteToWideChar、語系 ID、GetThreadLocale、CharNextA 等），
  `path_codepage=0` 讓路徑照系統 ACP 解讀（ACP 表示不了的路徑回報 8.3 短檔名）。字型名與畫字仍照 932：
  `CreateFontIndirectA` 換字型、逐字的 `ExtTextOutA`／`GetTextExtentPoint32A` 轉 W 版並把借用字換回原字。
  封包 `GameData\data<N>.pack` 依語言轉向 `lang\<語言>\GameData\`，存檔 `[save] dirs=SaveData`。
- **KiriKiri**（催眠日記）：`version.dll`。引擎內部字串是 Unicode，繪字與開檔走 W 版（GetProcAddress 動態取得），
  所以 `codepage=0` 一律照系統 ACP、不接管碼頁與語系。UI 字串是引擎先用系統 ACP 轉成 ANSI 再呼叫 A 版函式，
  碼頁沒有的字已經變成 `?`：`remember_w2a=1` 記下最近 64 筆「有字轉不出」的轉換（每筆最多 1024 位元組），
  `SetWindowTextA`、`CreateWindowExA`、`InsertMenuItemA`、`SetMenuItemInfoA`、`InsertMenuA`、`MessageBoxA`、`DrawTextA`
  與字型名收到**位元組完全相同**的字串時才改用原本的 Unicode 呼叫 W 版。`redirect_w=1` 讓 `patch.xp3` 依語言轉向。
  文字檔要以引擎選項 `locale_free` 打包（CP932 腳本轉 UTF-16）；引擎類別的 `compat_options` 讓工具在選免轉區輸出時代為開啟並重新打包。

## 工具端整合

Windows 版的「輸出完整遊戲」對支援的引擎（BGI、QLIE、KiriKiri）多三個選項：免轉區・繁簡雙語、免轉區・單一語言、一般。
輸出前會問「這份譯文是繁體還是簡體」（預設值依譯文用字自動偵測，並同步專案的 target_lang）。
繁簡雙語一次輸出兩種中文：另一種由 OpenCC 自動轉換（`galtl/tools/zhconv.py`；繁→簡 tw2sp、簡→繁 s2twp，
可選只換字形 t2s/s2t），以該語言的設定各自寫回、打包（專案裡的譯文不變，轉換的成品在專案的 `lang/<語言>/`）。
單一語言與一般模式可選輸出語言，和譯文不同時同樣自動轉換。
免轉區時原版檔案不覆蓋，成品放 `lang/<語言>/`，並自動放入元件、ini、啟動檔與 `fonts/`（內建圓體 GalTL Rounded）。
字型用輸出精靈「字型」步驟選的字型（預設是專案設定的 `font_name`；空白 = 依語言用 GalTL Rounded TC/SC）。日文用 `?=`：
MS Gothic 屬於 Windows 的「日文補充字型」，只有加了日文語言的 Windows 才有，繁中、簡中 Windows 預設沒有，
所以有就照用原版字型，沒有才換 GalTL Rounded J。專案 `font/` 裡的字型檔
（借字字型或自備字型）會放到 `lang/<語言>/fonts/` 私有載入，玩家不必安裝。實作在 `galtl/tools/compat.py`。

## 預設圓體 GalTL Rounded

`packaging/build_rounded_font.py` 在建置時下載 Resource Han Rounded 1.910（Cyano Hao，SIL OFL 1.1，固定雜湊），
把 wght=500（Medium）、ROND=100 算進字形，存成一般 CFF 字型 `GalTLRounded-J/TC/SC.otf`。
上游只有可變字型，而 GDI 只畫可變字型的預設粗細（ExtraLight），所以要先切成固定粗細。
這是 OFL 的衍生版：改用自己的名稱（不用保留名 "Source"）、保留原著作權聲明，授權檔 `OFL-ResourceHanRounded.txt` 一起附上。
CI 用 `compat/test/font_check.py` 以 GDI 確認家族名、字重 500、JIS X 0208 / Big5 / GB2312 全部有字、筆畫比 Noto Regular 粗。

## 建置與測試

- Windows：`compat\build.bat`（需要 Visual Studio C++ 工具與 Python），產物在 `compat\build\`。
- CI：`.github/workflows/compat.yml` 在 GitHub 的 Windows（英文語系）上建置，並用 `test/ansi_test.c`
  （模仿老遊戲、全用 A 函式與 Shift-JIS 位元組）驗證每一項接管；另跑一次不放元件的對照組，必須失敗。
  建置產物在該次執行的 Artifacts「galtl-compat-win32」。

## 已知限制（原型）

- 只支援 64 位元 Windows（轉送目標是 SysWOW64）。
- 沒接管：EnumFontsA（KiriKiri 用到）、GetTextMetricsA、CreateProcessA、DT_MODIFYSTRING 回寫、非 BMP 的借字。
- 寫檔不轉向；萬用字元搜尋只看語言資料夾或原版其中一邊，不合併兩邊的結果。
- 防毒軟體可能誤判這個元件。檔案資訊（VERSIONINFO）如實標示為 GalTL 元件，建置可重現、不含 PDB 路徑、未加殼，
  原始碼就在本資料夾。發行前請送掃；有誤判就向該廠商提交誤判回報
  （Microsoft：https://www.microsoft.com/en-us/wdsi/filesubmission ，以軟體開發者身分），必要時使用程式碼簽章。
