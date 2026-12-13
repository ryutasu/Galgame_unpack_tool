# Unity 自製腳本引擎（`GameMaterial/data.dsm`）

GUI 引擎名 `unity_dsm`。對象是某開發者用 Unity（Mono，2016 年前後的 Unity 5）自己寫的 KAG 風格腳本系統，
不是通用 Unity 資產解包。已知作品：催眠スイッチ（`config_saiminswitch.json`）。

## 偵測（刻意很窄）
同時要有：`GameMaterial/data.dsm`（BOM＋base64）或 `GameMaterial/data.txt`，以及 `<exe 名>_Data/Managed/Assembly-CSharp.dll`。
一般 Unity 遊戲沒有 `GameMaterial/`，不會被認成這個引擎。

## 格式（反組譯 `Assembly-CSharp.dll` 的 `LoadScenarioScript` 得知）
- `data.dsm`：UTF-8 BOM ＋ base64 ＋ CRLF。內容是 AES-256-CBC／PKCS7（`RijndaelManaged` 預設），
  金鑰與 IV 依序取自 `Rfc2898DeriveBytes(密碼, UTF-8(salt), 1000)` 的 32＋16 位元組（HMAC-SHA1）。
  加密是固定 IV，所以不改譯文時重新加密與原檔逐位元組相同。
- `GameMaterial/data.txt` 存在時遊戲改讀這個明文檔（開發用）；本引擎照遊戲的順序取。
- 劇本以 CR/LF 切行、丟掉空行：`;` `*` `@` `/` 開頭略過（`*` 是標籤），`[` 開頭是指令，其餘每行一句。
  `[OnName num="名字"]` 是說話人；`[SQ]`…`[s]` 之間 `[link]` 後面的行是選項文字；`[r]` 換行。
- 指令切法：去掉方括號、引號換空白、以空白與 `=` 切開。所以名字不能含空白、`=`、引號。
- `system/name`：「名字 R G B」，名字欄顏色依說話人查表；`その他` 是寫死的預設列，不翻。
- 存檔與已讀記錄用行號記位置：回寫一句換一行、總行數不變，譯文換行轉成 `[r]`。
- 背景 `.psm` 是 PNG 第一個位元組加 100；遊戲先找 `.png` 再找 `.psm`。立繪 `fgimage/<g>_a_<f>.png`，語音 `voice/<s>.ogg`。
- 字型：腳本沒有指定字型，用 Unity 內建字型，中文靠 Windows 系統字型補字，不需要借字。

## 輸出
`out/GameMaterial/data.dsm`（遊戲原本讀 `data.txt` 時輸出 `data.txt`）與改過的 `out/GameMaterial/system/name`。
「輸出完整遊戲」預設略過 `GameMaterial/SaveData/`。

## 免轉區
不需要：Unity／Mono 全程 Unicode，劇本是 UTF-8，檔名與路徑也走 Unicode API。

## 沒見過的同類遊戲
解包時會先用設定檔的金鑰，再試所有內附設定檔的金鑰。都解不開時錯誤訊息會說明怎麼用 ILSpy 找密碼與 salt
（搜尋 `DecryptString`／`GenerateKeyFromPassword`），寫進新的 `config_<slug>.json`。

## 沒抽的文字
- 寫死在 `Assembly-CSharp.dll` 的少數字串（例：地圖畫面的兩句提示）；要改得改 dll，不在範圍內。
- 介面文字多半是 `sysimage/` 等資料夾的圖片。
