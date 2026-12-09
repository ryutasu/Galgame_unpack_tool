# 多人協作：合併多位組員的譯文

情境：每位組員各自用工具解包自己那份遊戲、建立完整專案、翻譯其中一部分，再把成果交給統整者。
統整者把所有人的譯文合併進自己的主專案。不經 GitHub、不架伺服器，檔案只在成員本機之間傳遞
（譯文屬機密，見 README 機密守則）。

## 組員要做的

1. 第一次使用時在工具設定填自己的名稱（`galtl.settings.set_user_name`，存在本機，不寫進專案）。
   之後每次改譯文都會記下譯者（`translator`）與時間（`updated`，UTC）。
2. 翻完一部分，交出以下任一種：
   - **譯文包**（建議）：`Project.export_translations("小明.galtr", "小明")`。單一小檔，只含 id、原文雜湊、
     譯文、譯者、時間、狀態、留言，不含原文。
   - 整個專案資料夾（不含 `work/`、`out/`）。
   - 已打包的漢化版遊戲資料夾（沒有專案檔時的最後手段）。

## 統整者要做的

```python
from galtl import collab, settings
from galtl.project import Project

main = Project.load("主專案")
s = collab.merge_many(main, [
    collab.from_translations("小明.galtr"),
    collab.from_project("小華的專案"),
    collab.from_game(main, "小美的漢化版遊戲", "小美"),
])
main.save()                         # 已直接採用的譯文
s.save(collab.session_path(main))   # 衝突清單可以之後再處理
```

`MergeSession` 內容：
- `adopted`：直接採用的條數（只有一份譯文，或多份譯文完全相同；相同時採已校對或最新那份的譯者資訊）
- `conflicts`：多份譯文不同。每條保留所有候選（含主專案自己的），候選有來源、譯文、譯者、時間、狀態；
  主專案在決議前不變，**不會靜默覆蓋**。
- `mismatched`：原文雜湊不同（對方遊戲版本不同或重新抽取過），不自動採用，附對方譯文供參考。
- `unknown`：來源有、主專案沒有的條目 id。
- `unaligned`：從漢化版遊戲抽取時，條目數對不上而整個略過的場景。

決議：
- 批次：`s.resolve("translator:小明")`（優先指定譯者）、`s.resolve("reviewed")`（優先已校對）、
  `s.resolve("newest")`（優先最新）。選不出唯一答案的留著。可依序呼叫多個策略。
- 逐條：`conflict.choice = 候選索引`，或 `conflict.custom = "手動改寫"`。
- `s.apply(main.entries, settings.user_name())` 把已決議的寫回並移出清單，再 `main.save()`、`s.save(...)`。
- 合併到一半可關掉，下次 `collab.MergeSession.load(collab.session_path(main))` 繼續。
- 留言一律取聯集。

## 從漢化版遊戲抽取

用主專案的引擎對該資料夾 `unpack` + `extract`。回寫後條目 id 可能改變（例如 BGI 的 id 含字串池偏移），
所以**同場景內依順序對齊**，場景條目數不同就整個略過；抽出的文字和原文相同視為沒翻。
借字表（`options["charmap"]`，原字 → 借字）會反向還原；`from_game(..., charmap=...)` 可另外指定。
這條路無法核對原文，也沒有譯者時間資訊，請優先用譯文包。

## 需要引擎配合

- **id 不受回寫影響**：建議 id 用「腳本名#序號」（同腳本內第幾句），而不是位元組偏移。
  KiriKiri 目前是「檔名#行號」，回寫不換行就穩定；BGI 目前是「檔名#字串池偏移」，回寫後會變。
  改 id 會讓既有專案對不上，需要搭配一次性的 id 轉換（`galtl.project.merge` 依 id 帶回譯文的地方）。
- **借字表隨成品輸出**：打包時把實際使用的借字表寫進 `out/`（例如 `out/galtl_charmap.json`），
  統整者拿到別人的漢化版時才能還原；目前預設用主專案自己的表。
- **`extract` 對已回寫的腳本也要能跑**，且條目數與順序和原版一致（選項、UI 字串也要照順序出現）。
