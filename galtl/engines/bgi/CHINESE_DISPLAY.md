# BGI 中文顯示：方案 A（借字表）與方案 C（SJIS 隧道＋注入 DLL）

以下所有結論都**還沒用真實 BGI 遊戲驗證**。

## 背景

BGI 用 ANSI API 處理文字：腳本字串是 CP932 位元組，繪字時把 CP932 交給 Windows（GDI）轉成 Unicode 再找字形。
所以譯文的每個字都必須能用 CP932 表示，否則一定得改 exe 或注入 DLL。

## 方案 A：CP932＋借字表（已實作）

流程：

1. `make_charmap(entries)`（`engine.py`）掃描全部原文與譯文，找出 CP932 沒有的字，
   各分配一個**沒有出現在任何原文或譯文裡**的 CP932 漢字碼位（優先序：IBM/NEC 擴充漢字 → 第二水準由後往前 → 第一水準由後往前，共約 6,600 個可借）。
2. 把結果放進 `options["charmap"]`，`inject` 寫入前會自動替換；替換後還是編不了的條目會保留原文，並由 `verify` 列出。
3. `bgi_inject.charmap_table(cmap)` 輸出 TSV（真正的字、借用字、借用字的 Unicode 與 CP932 碼），交給字型重製。

**簡體的可行程度**：

- 可行，但**一定要重製字型**。遊戲畫的是借用字的字形（例如「这」被寫成 `ED40`，畫出來是「纊」）。
  字型要在借用字的 Unicode 位置畫上真正的字（`borrowed_unicode` 欄），並讓遊戲用這個字型
  （換掉遊戲指定的字型檔，或用 Font Manager 類工具改字型名）。
- 繁體大多在 CP932 裡（但不是全部），簡體缺字多：一部作品通常會缺上千字，6,600 個碼位一般夠用，
  但會借走罕用日文漢字，那些字在遊戲裡就不能再以原字形出現（工具已避開原文和譯文裡出現過的字）。
- 同一份腳本同時給繁體和簡體版：兩版各自產生借字表、各自重製字型，等於發兩套補丁。
- 優點是不改 exe、不注入 DLL，補丁只有腳本和字型。
- 風險：遊戲內建的系統文字（選單、存檔畫面）若用別的字型繪製，借用字會顯示成日文漢字。

## 方案 C：SJIS 隧道＋注入 DLL（只做設計，未實作）

原理：把 CP932 沒有的字編碼到 **CP932 未指派的雙位元組碼位**（不佔用任何真實字），
注入 DLL 攔截繪字 API，在轉 Unicode 時把這些碼位換回真正的字，字型就用一般的中文字型，不必重製。

### 需要的外部元件

| 元件 | 用途 | 狀態 |
|---|---|---|
| [UniversalInjectorFramework](https://github.com/AtomCrafty/UniversalInjectorFramework)（UIF） | 代理 DLL（`d3d9.dll`、`winmm.dll` 等）放在 exe 旁邊載入；Text Processor 把 ANSI API 轉成 W 版本（`conversion_codepage` 932），並可套用隧道解碼（`use_tunnel_decoder`、`tunnel_mapping`）；Font Manager 可改字型名與 charset、載入不安裝的字型檔 | README 已讀；授權條款、完整 hook 清單未確認 |
| VNTranslationTools 的 SJIS 隧道編碼 | UIF 實作的編碼方式，最多可對應 3,422 字；`tunnel_mapping` 必須與編碼端產生的對應字串一致 | 碼位範圍未讀到原始碼，需確認 |
| Locale Emulator（選用） | 非日文系統區域時執行 | 另行下載 |

### 我們這邊要做的事

1. 在 `bgi_inject` 加隧道編碼器：產生與 UIF 解碼端一致的碼位分配與 `tunnel_mapping` 字串
   （要先讀 VNTranslationTools／UIF 原始碼確認演算法，不能猜）。
2. `repack` 額外輸出 `uif_config.json`（Text Processor＋隧道對應＋Font Manager 指定中文字型）與代理 DLL。
3. 用真實 BGI 遊戲確認：BGI 的繪字路徑（`GetGlyphOutlineA` 等）有被 UIF 攔到、斷行與字數計算不受影響、
   exe 是 32 位元時 DLL 也要 32 位元。

### 取捨

- 優點：簡繁都能完整顯示、用一般中文字型、不重製字型，同一套工具兩個版本只差譯文。
- 缺點：補丁要附 DLL（有些防毒會誤報），並受 UIF 授權條款約束（待確認）；每作仍要測試 hook 是否生效。

建議：先用方案 A 出第一版（已可用），同時拿一款真實遊戲試方案 C；C 若驗證可行，長期以 C 為主。
