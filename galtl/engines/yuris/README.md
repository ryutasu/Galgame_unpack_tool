# yuris — YU-RIS 引擎（`.ypf` / `.ybn`）

GUI 引擎 `yuris`：`engine.py`（Engine 外掛）、`ypf.py`（YPF 封包讀寫）、`ybn.py`（YSCM / YSTL / YSTB 解析與回寫）。
純標準庫，不需要 yuri。

## 支援範圍

| 項目 | 內容 |
|---|---|
| 封包 | YPF 版本 477–499（64 位元偏移、MurmurHash2 檔名與資料雜湊）；實測 0x1DF（479） |
| 腳本 | YSTB 300 版以後；XOR 金鑰預設 `d3 6f ac 96`，不對時用行號段自動猜，也可在 `options.key` 指定 |
| 可翻譯 | `WORD` 指令（一句台詞/旁白；`名字「台詞」` 拆出說話人）、E-ris 選項 `GOSUB[#="ES.SEL.SET" PSTR…]` 的字串 |
| 腳本範圍 | 預設只收原始碼路徑含 `\scenario` 的腳本（`options.scripts` 可改）；都沒命中時收全部含台詞的腳本 |
| 打包 | 重建同名 `ysbin.ypf`（依遊戲內相對路徑輸出，例如 `out/pac/ysbin.ypf`）：原檔整份照抄、改過的腳本接在檔尾並改索引；不改譯文時逐位元組相同 |
| 免轉區 | exe 靜態匯入 `version.dll`，用 version.dll 代理；存檔資料夾 `savedata` 待實機確認 |

實測（Ｍ.Ｃ.催眠研究 case真志保）：ysbin.ypf 180 檔、173 個 YSTB 全部解析且原樣重建一致；
劇本 57 個腳本、17,456 條（旁白 10,452、台詞 6,970、選項 20、說話人 14），解包約 0.3 秒。

## 格式重點

- YPF 索引的檔名長度要先 XOR 0xFF 再查換位表（`ypf.NAME_LEN`），檔名每位元組 XOR 0xFF。
- 資料之間有約 1 KB 的亂數填充，所以重建不重排，只在檔尾追加改過的檔。檔尾加 `GALTL-PATCHED\0`
  標記，解包時拒絕漢化後的封包（`allow_patched` 可略過）。
- YSTB 的參數段每筆 12 位元組，資料段依參數順序連續排放；回寫時重排資料段並更新偏移。
  `IF`/`ELSE`（3 參數）、`LOOP` 只有第一個參數指向資料段，`RETURNCODE` 不指向。
- 一個 `WORD` 就是一行，譯文的換行會被拿掉；選項字串裡和引號相同的字改成全形。
- 腳本 id 用 `yst_list.ybn` 記的原始碼路徑（例如 `data/script/userscript/scenario/hare01.txt#12`），
  `#` 後是腳本內第幾個可翻譯單元；回寫不改單元數，所以漢化後重抽 id 不變。

## 待辦

- 預覽：`MAC.BG` 等巨集參數已看得到背景名，但測試遊戲只給了 ysbin / se / cgsys 三個封包，背景與立繪封包待補。
- 使用者實機確認：漢化後能否正常顯示、選項、存讀檔、免轉區。

---

# 舊工具（yuri 反編譯，保留參考）


## 用在哪

| 游戏 | yst*.ybn | 密钥 |
|---|---|---|
| 催眠委員長 | 186 | 默认 `0xD36FAC96`（`--key` 省略） |
| M.C.催眠研究 Case六花 | 186 | **未加密，`--key 0`** |
| M.C.催眠研究 Case真志保 | 173 | **未加密，`--key 0`** |

三作的 `ysc.ybn`（命令表）逐字节相同，md5 `d3db5b94253049d9aa1504a526137cd4`。

## 格式特征

- 魔数 `YSTB`（列表文件 `YSTL`、单脚本 `YSTD`），版本 `0x1DF` = **479**
- 前 32 字节是明文头：`4s7I` = magic, ver, ncmd, lcmd, larg, lexp, llno, pad
- 之后依次是 命令段 / 参数段 / 表达式段 / 行号段，**四段用同一个 4 字节循环 XOR**
- 字串是 CP932

判断密钥对不对：拿 `ystNNNNN.ybn` 第 33 字节起按候选钥解命令段，
解出 `906dac96 906dac96 …` 这种 4 字节一循环的规律串 = 钥不对（那其实是明文被多 XOR 了一次）。
`--key 0` 能解出行号 9、10、11、12… 递增，就说明文件根本没加密。

## 工具

| 文件 | 作用 |
|---|---|
| `decompile_yuris.py` | 调 yuri 把 `ysbin/*.ybn` 反编译成 `.yst` 源码，按原始路径还原 |
| `extract_text.py` | 从 `.yst` 抽「说话人：台词」纯文本，保留标签/选项，并标注**选项去向** |

第三方依赖**不在本仓库**：

| 依赖 | 获取 / 版本 | 说明 |
|---|---|---|
| yuri | clone 自 <https://github.com/shimamura-sakura/yuri>（当前 commit `183b85e`） | 不含 LICENSE，再分发前问作者 |
| Python | **3.13**（3.12 / 3.14 都不行） | yuri 的硬性要求 |
| pip 包 | `murmurhash2` `xor_cipher` `deflate` | 可放外部 venv，或用 `uv run --with` 临时装 |

`extract_text.py` 只用标准库，任意 Python 3 都能跑；只有 `decompile_yuris.py`
需要 yuri 和上面三个包。

## 用法

yuri 放在仓库外，用 `YURI_HOME` 或 `--yuri` 指过去：

```bash
cd A:/Galgame/_unpack-scenario
export YURI_HOME="E:/Software/galgame/yuri"

# 1) 反编译（uv 临时环境，不落 venv）
uv run --python 3.13 --with murmurhash2 --with xor_cipher --with deflate \
    python galtl/engines/yuris/decompile_yuris.py <游戏>/ysbin <游戏>/_yst --ver 479 [--key 0]

# 2) 抽纯对话（只用标准库）
uv run --no-project python galtl/engines/yuris/extract_text.py \
    <游戏>/_yst/data/script/userscript/scenario  <游戏>/script_text
uv run --no-project python galtl/engines/yuris/extract_text.py \
    <游戏>/_yst/data/script/userscript/scenario2 <游戏>/script_text2
```

- `--ver` 取头部版本号；报结构错误时试 480 / 481 等邻近版本。
- `--key` 省略 = 引擎默认 `0xD36FAC96`；`--key 0` = 不加密。
- `--yuri DIR` 可覆盖环境变量。
- `extract_text.py` 只扫单层目录、只收 `.txt`，所以 `scenario` 与 `scenario2` 必须各跑一次。

环境重建（换机器时，全部在仓库外）：

```bash
git clone https://github.com/shimamura-sakura/yuri E:/Software/galgame/yuri
export YURI_HOME="E:/Software/galgame/yuri"

# 方式 A：用 uv 临时环境（推荐，不建 venv）
uv run --python 3.13 --with murmurhash2 --with xor_cipher --with deflate \
    python galtl/engines/yuris/decompile_yuris.py <ysbin> <out>

# 方式 B：外部 venv（不想每次装包时）
uv venv --python 3.13 E:/Software/galgame/yuri-venv
uv pip install --python E:/Software/galgame/yuri-venv/Scripts/python.exe \
    murmurhash2 xor_cipher deflate
E:/Software/galgame/yuri-venv/Scripts/python.exe \
    galtl/engines/yuris/decompile_yuris.py <ysbin> <out>
```

## 文本产物格式

```
【04_asakyou03】              场景标签（来自 #=04_asakyou03）
輝：ん？　あれは……            有说话人的台词（原文是 輝「ん？…」）
まだ学園には俺が催眠をかけて…   没有说话人的旁白
【选项】                     选择点
  1. 彩陽を追う  → #asa_tougou01 · 又一处【选项】
  2. 文佳を追う  → #asa_senntaku02 → scenario_start.txt
```

说话人靠 `名前「台词」` 前缀切分（名字 1~12 字且不含标点才认定为说话人，避免把旁白的「」误判）。

### 选项去向怎么来的

E-ris 的选项是三段式，都在同一个 yst 里：

```
GOSUB[#="ES.SEL.GO"  PSTR="asa_tougou01" PSTR2="asa_senntaku02" …]   ← 每个选项的跳转标签
GOSUB[#="ES.SEL.SET" PSTR="彩陽を追う"      PSTR2="文佳を追う"      …]   ← 显示文本
… WAIT … GO[#=$gStr1086]                                            ← 按选择结果跳
```

GO 表与 SET 表按下标对齐 = 「第 n 个选项 → 标签」，再顺标签往下走：

| 记号 | 含义 |
|---|---|
| `→ #X` | 显式跳转到本文件标签 X |
| `⇢ X` | 段末没有 GO，执行顺序落入下一个标签 X（YST 标签不阻断执行） |
| `→ xxx.txt` | 落到另一个剧本文件 |
| `· 又一处【选项】` / `· 剧本结束` | 链尾情况 |
| `A / B` | 段内有多个按 flag 条件跳的 GO |

解析细节：同一行可能有多个标签（`#=SCENARIO_START;#=SCENARIO_LOGO`）；
`RP_10x`（回想）、`SCENARIO_*`（回标题）属于顺带分支，所以同目录剧本文件优先；
最多跟 4 跳。`--no-target` 关掉箭头列。

## 已知损失

- 宏在编译期展开、局部变量名编译成下标，产物里会有 `@gInt1139` 这类名字，还原不了原名；
  台词、标签、参数是完整的。
- 汉化替换要走 yuri 的 recompile 流程（`yuri/yuricom.py`），本工具不覆盖。
