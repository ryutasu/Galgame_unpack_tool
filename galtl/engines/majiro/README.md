# majiro — Majiro 引擎（`.mjo`）

## 用在哪

| 游戏 | 剧本目录 | 章节 |
|---|---|---|
| 3つの催眠 | `scenario/*.mjo`（33 个，其中剧情 11 个） | `three` → `three01` … `three10` |

## GUI 引擎（`majiro`）

`engine.py` 是完整的 Engine 外掛：偵測 `MajiroArcV3.000` 封包 → 解出含台詞的 `.mjo` → 抽取 → 回寫 → 重建同名 `.arc`。

| 項目 | 做法 |
|---|---|
| 封包 | `arc.py`：索引（雜湊排序）與檔名原樣保留，資料按原本實體順序重排；不改時重建與原檔逐位元組相同。只能替換既有檔案 |
| 抽取 | 每個 `text`(0x840) 是一句；「【名字】」後接 `line` 的是說話人，名字另列 `_names#n`，譯一次套全部 |
| 回寫 | `mjo_lib.rebuild`：換字串後重算相對跳轉（0x82c 等與 0x847）、`switch` 表、入口表與主入口，再重新加密 |
| 中文 | CP932 沒有的字自動借字（同 BGI/QLIE），輸出 `galtl_charmap.json` |
| 成品 | `out/scenario.arc`，覆蓋遊戲裡的同名檔 |
| 免轉區 | 代理 `winmm.dll`（exe 靜態匯入），存檔 `savedata\`；尚未做 exe 靜態分析與實機確認 |

3つの催眠：12 個腳本、6,492 句＋11 個說話人名；全部改成不同長度的譯文後，跳轉結構與原檔一致，重新解包讀得回譯文。
沒做：選項與系統介面字串（`pushstr`，多半是檔名）、遊戲畫面預覽（`.rct`/`.rc8` 圖檔未轉換）。

## 格式特征

- 魔数 `MajiroObjX1.000` = **加密**；`MjPlainBytecode` = 明文
- 头 `0x10` 起：primary、行数、入口点个数；`0x1c` 起是 `(hash, offset)` 入口表（8 字节一组）
- 入口表末尾 4 字节是数据段长度，之后是数据段
- **加密方式**：数据段与一张 1024 字节固定表循环 XOR（`mjo_lib.KEY`，`data[i] ^= KEY[i & 0x3FF]`），
  表在库里硬编码，不用从 exe 挖
- 指令是定长/变长混合的字节码，字符串为 CP932，调用靠 4 字节函数哈希（`syscall $718EF651` = 跳转脚本）

## 工具

| 文件 | 作用 |
|---|---|
| `mjo_lib.py` | 核心库：`Mjo` 类（解密 + 头解析）、`decode()` 指令解码器 |
| `extract.py` | 批处理：全量反汇编 + 剧情章节的阅读版与汇总 md（`--json` 另出结构化数据） |
| `inspect_mjo.py` | 单文件体检：入口点、行数、指令数、前 N 条指令（`python inspect_mjo.py <a.mjo> [条数]`） |

**游戏相关数据一律不写进脚本**，全部放在本目录的 `config_<slug>.json`：

| 字段 | 作用 |
|---|---|
| `game` | 汇总 md 的标题 |
| `chapters` | 处理哪些 `.mjo` 及顺序；元素可以是文件名，或 `{file, title}` |
| `functions` | syscall 哈希 → 语义（image / bgm / script…），由调用形态与参数字符串反推 |

不传 `--config` 也能跑：按目录里的 `.mjo` 文件顺序处理、标题即文件名，
只是没有章节标题和〔背景/BGM〕标记。

## 用法

纯标准库，系统 Python 即可（也可 `uv run --no-project python`）：

```bash
cd A:/Galgame/_unpack-scenario
CFG=galtl/engines/majiro/config_3tsunosaimin.json

# 剧情：11 章
python galtl/engines/majiro/extract.py "3つの催眠/scenario" "3つの催眠/out" --config "$CFG"

# 单文件排查
python galtl/engines/majiro/inspect_mjo.py "3つの催眠/scenario/three01.mjo" 40
```

`extract.py` 的默认值 `../scenario`、`../out` 是相对当前目录的，**建议显式传参**。

`--json` 会额外给每个剧情章节写一份 `json/<章节>.json`（每句的字节码偏移、源码行号、说话人、
场景切换注解）。日常阅读 / 翻译用不到，只在写二次工具时才加。

## 产物

```
out/
├─ script/
│  ├─ _scenario.md     汇总：目录 + 每章全文（阅读用这份）
│  └─ 00_<chapter>.txt 单章阅读版，按 chapters 顺序编号
└─ asm/                全部 .mjo 的反汇编，按原文件名平铺（33 个，不分剧情/系统）
```

汇总和单章正文放同一层（`script/`），跟 bgi / topcat 的 `_scenario.md` 与 `<名称>.txt` 同目录的做法一致。

`json/` 只在加 `--json` 时生成；解密后的字节码（`.dec`）不再输出——需要时一行
`Mjo(path).code` 就能拿到，没必要落盘。

**产物顺序**：

| 位置 | 顺序来源 |
|---|---|
| `script/00_three.txt` … `10_three10.txt` | `config.chapters` 的数组顺序，两位数字是序号 |
| `script/_scenario.md` 的目录与正文 | 同上，`<a id="ch-00">` 的编号跟着走 |
| `asm/` | 原目录的文件名字典序（与 `scenario/*.mjo` 一一对应） |

`chapters` 只写文件名，不写标题——游戏里没有章节标题字符串时不臆造，输出就用文件名；
真有的作品可以在配置里给 `{"file": "...", "title": "..."}`。

## 注意

- `.dec` 是「解了密但没反汇编」的中间产物，想用别的反汇编器可以直接喂它。
- 说话人名会随每句重复出现（引擎就是这么调的）；主角独白与叙述本来没有名字，不是漏解析。
- 章节顺序由脚本内 `syscall $718EF651` 的跳转链确认，不是按文件名排的。
