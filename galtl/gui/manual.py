"""內建使用說明：說明 → 使用說明（F1），各對話框的「說明」鈕直接跳到對應段落。"""
from __future__ import annotations


from .i18n import tr
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QListWidget, QTextBrowser, QVBoxLayout

# (錨點, 目錄標題, 內文 HTML)。內文只寫操作，不寫程式內部名詞。
SECTIONS = (
    ("start", "開始：開啟遊戲", """
<p>YumeTrans 會把遊戲的台詞抽出來讓你翻譯，翻完再做成可以直接玩的中文版。原遊戲資料夾不會被修改。</p>
<ol>
<li>按工具列的「<b>開啟遊戲</b>」，選遊戲資料夾（有遊戲主程式 .exe 的那一層）。</li>
<li>工具會自動辨識引擎。沒見過的遊戲會自動試跑幾種組合，找出能抽出台詞的方式。</li>
<li>選一個<b>空資料夾</b>當專案資料夾。譯文、備份與成品都放在這裡。</li>
</ol>
<p>之後要接著翻，按「<b>開啟專案</b>」選這個專案資料夾就好。</p>
<p>辨識失敗時會跳出「遊戲診斷」，說明卡在哪一步。可以按「存成文字檔」交給開發者。</p>
"""),
    ("translate", "翻譯與校對", """
<ul>
<li>左邊是場景清單，中間是原文與譯文對照表，右邊是遊戲畫面預覽。</li>
<li>在下方的譯文框輸入，按 <b>Enter</b> 存入並跳到下一句；要換行按 <b>Shift+Enter</b>。</li>
<li>每次修改都會自動儲存，也可以按 Ctrl+S 手動儲存。</li>
<li>選取句子後按 <b>Ctrl+R</b> 標為已校對。上方的搜尋框可以找原文、譯文或說話人。</li>
<li>預覽會照遊戲的文字框大小換行。超出文字框時，狀態欄會提醒。</li>
<li>Ctrl+滾輪或 Ctrl +/- 可以調整文字大小。版面可以在「檢視 → 預設版面」切換或還原。</li>
</ul>
"""),
    ("collab", "多人協作", """
<p>組員各自用同一款遊戲建專案、各翻一部分，最後由一個人統整：</p>
<ol>
<li>每個人先在「協作 → 設定我的名稱」填名字，譯文會記下是誰翻的。</li>
<li>組員翻完後，按「協作 → 匯出譯文包」，把 .galtr 檔交給統整的人。</li>
<li>統整的人按「<b>合併譯文</b>」，加入組員的譯文包、專案資料夾或漢化版遊戲，再按「合併」。</li>
<li>同一句有不同譯法時會列成衝突，可以逐條選，或用批次策略一次處理。</li>
</ol>
<p>沒處理完的衝突關掉視窗也會保留，下次打開會接著做。</p>
"""),
    ("mt", "自動翻譯", """
<p>自動翻譯會先替還沒翻的句子產生譯文，標成「<b>機翻待校</b>」，讓你逐句校對。</p>
<ol>
<li>第一次使用先到「翻譯 → 自動翻譯設定」，按「下載」取得本機模型（需要幾 GB 空間）。也可以填外部服務的網址。</li>
<li>按「<b>自動翻譯</b>」，選範圍（目前場景、選取的句子或全部）。</li>
<li>校對後選取句子按 Ctrl+Shift+R「確認譯文」，就會變成已翻譯，譯者記成你。</li>
</ol>
<p>人名與固定用語可以在「翻譯 → 術語與人名表」先填好，自動翻譯會照表翻。</p>
<p>用外部服務時，原文會傳到那個服務。開始前會再提醒一次。</p>
"""),
    ("export", "輸出成品", """
<p>翻完後按工具列最右邊的「<b>輸出完整遊戲</b>」，照精靈的步驟做：</p>
<ol>
<li><b>輸出方式</b>：建議用「免轉區・繁簡雙語」，玩家在中文 Windows 直接雙擊就能玩，不需要 Locale Emulator。
這個遊戲不支援免轉區時，會改成一般版（玩家要用日文語系或 Locale Emulator 執行）。</li>
<li><b>譯文語言</b>：工具會依譯文用字判斷是繁體還是簡體，通常不用改。另一種中文會自動轉換，專案裡的譯文不會變。</li>
<li><b>字型</b>：免轉區版選遊戲裡要用的中文字型，預設就可以，字型會放進成品，玩家不用安裝。
一般版不用設定，需要時工具會自動產生借字字型。</li>
<li><b>輸出位置</b>：選一個新的空資料夾。原遊戲資料夾不會被修改。</li>
<li><b>完成</b>：會告訴你成品在哪、玩家怎麼開始玩，以及要注意的地方（例如還有幾句機翻待校）。</li>
</ol>
<p>每次輸出都會用最新的譯文重新打包並自動校驗，不需要另外按打包。</p>
<p>只想給已經有遊戲的人一份補丁，可以在第一步展開「進階」，選「只輸出補丁檔」。</p>
"""),
    ("font", "字型與借字字型", """
<p>很多老遊戲只認日文字，遊戲原本的字型顯示不了部分中文字。工具會這樣處理：</p>
<ul>
<li><b>免轉區版</b>：相容元件會把中文畫出來，字型放在成品裡，玩家不用安裝。</li>
<li><b>一般版</b>：需要時自動用內建的思源黑體產生「借字字型」，放在成品的「漢化字型」資料夾，附安裝說明。
玩家第一次玩之前要先安裝這個字型。</li>
</ul>
<p>想用自己的字型當底，可以在精靈的「字型」步驟展開「進階」來選。請確認它的授權允許隨遊戲散佈。</p>
"""),
    ("trouble", "遇到問題", """
<ul>
<li><b>成品打不開或出現錯誤</b>：先確認輸出位置是新的空資料夾，再重新輸出一次。還是不行的話，把錯誤訊息截圖或複製下來交給開發者。</li>
<li><b>遊戲裡出現方框或亂碼</b>：一般版請確認玩家已安裝「漢化字型」資料夾裡的字型。免轉區版可以在精靈的「字型」步驟換一個字型。</li>
<li><b>遊戲更新或換了版本</b>：按「檔案 → 重新解包」，已翻的譯文會保留。</li>
<li><b>視窗或工作卡住</b>：進度視窗都可以關掉。不能中途停止的步驟會在背景做完再通知你。</li>
</ul>
<p>所有錯誤訊息都會寫出原因與下一步。看不懂的話，把訊息整段複製給開發者即可。</p>
"""),
)


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("YumeTrans 使用說明")
        self.resize(820, 600)
        self.toc = QListWidget()
        self.toc.setMaximumWidth(200)
        self.view = QTextBrowser(openExternalLinks=True)
        html = []
        for key, title, body in SECTIONS:
            self.toc.addItem(tr(title))
            html.append(f'<h2><a name="{key}"></a>{tr(title)}</h2>{tr(body)}')
        self.view.setHtml("".join(html))
        self.toc.currentRowChanged.connect(lambda r: self.view.scrollToAnchor(SECTIONS[r][0]))
        row = QHBoxLayout()
        row.addWidget(self.toc)
        row.addWidget(self.view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("關閉")
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(row, 1)
        lay.addWidget(buttons)

    def go(self, section: str):
        keys = [k for k, _t, _b in SECTIONS]
        if section in keys:
            self.toc.setCurrentRow(keys.index(section))
            self.view.scrollToAnchor(section)


_window: HelpDialog | None = None


def show_help(parent=None, section: str = "start") -> HelpDialog:
    """非模態說明視窗（同時只開一個），跳到指定段落。掛在呼叫它的視窗下，對話框開著時也能操作。"""
    global _window
    top = parent.window() if parent else None
    if _window is not None and _window.parentWidget() is not top:
        _window.close()
        _window = None
    if _window is None:
        _window = HelpDialog(top)
        _window.finished.connect(_forget)
    _window.show()
    _window.raise_()
    _window.go(section)
    return _window


def _forget():
    global _window
    _window = None
