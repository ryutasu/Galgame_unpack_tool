# bgi — BGI / Ethornell（`BurikoCompiledScriptVer1.00`）

## 用在哪

| 游戏 | 输入 | 内部工程名 | 规模 |
|---|---|---|---|
| 操心術０ | `original/`（137 个无扩展名脚本） | SoushinjutsuZero | 123 场景 / 43,382 行 |
| 操心術∞ | `original/`（143 个） | SoushinjutsuMebius | 128 场景 / 37,777 行 |
| 放課後催眠倶樂部 | `original/`（40 个） | HoukagoSaiminClub | 31 场景 / 9,373 行 / 3 组选择 |
| 放課後催眠倶樂部2 | `original/`（37 个） | HoukagoSaiminClub2 | 29 场景 / 7,464 行 |

各作用同一份工具，只是工作目录和 `--config` 不同：
`config_soushinjutsu.json`（操心術０/∞）、`config_houkago.json`（放課後 1/2）。

## 格式特征

```
0x00  0x1C   magic "BurikoCompiledScriptVer1.00\0"
0x1C  u32    header_size   -> 代码区起点 = 0x1C + header_size
代码区       dword 记录流，结尾 0xF9 0xF4
字符串池     CP932 明文，\0 结尾
```

记录是「dword 类型 + dword 操作数」：

| 记录 | 操作数 | 含义 |
|---|---|---|
| `0x7F <池基址> <行号>` | 2 | 源码行号 |
| `0x03 <字符串偏移>` | 1 | 引用字符串池里的一个串 |
| `0x10 0 04 0x20 11 2 4 03 <文本> 09 2` | — | 菜单项（逐字节固定） |
| `0x3F 2 0x160` | 2 | 菜单收尾（各作固定） |
| `0xF9 0xF4` | — | 代码区结束 / 字符串池开始 |

台词还原：每条正文都是「push 说话人名 → push 正文 → call message」，名字会被重复引用。
按引用顺序走，用**后一条引用**判定类型：

```
text -> message               旁白 / 无名字的台词
name(text) -> text -> message 带说话人的台词
其他                          参数（窗口位置「中」、人名注册等），丢弃
```

## 章节结构表怎么读

`_scenario.md` 开头的流程表按**源码行**列出，选项和目标都标在原来的行上：

```text
L48   提示    晶の章をスキップしますか？
L50   【选项】スキップする ／ スキップしない
         1. スキップする   → L54（跳转 0x440） → flow_S2（L58）
         2. スキップしない → L57（3F 0x151=0） → flow_S2（L58）
L54   【选项 1（スキップする） 目标】跳转 0x440
L57   【选项 2（スキップしない） 目标】3F 0x151=0
L58   flow_S2   ← 选项 1（スキップする）、2（スキップしない）
L59   【dispatch】比较选项结果并跳转
```

- `提示` = 选项前的提示语（后面紧跟 `message`），不是选项；
- `【选项】` = 选项文本出现的行，缩进行是每个选项的目标；
- `【选项 N 目标】` = 该选项的跳转目标行，后面写这一行实际做了什么
  （调用场景 / 写变量 / 跳转）；
- `【dispatch】` = 比较选项结果并执行跳转的代码行；
- 场景调用行后面的 `← 选项 …` 表示这个场景是从哪个选项走到的；
- 两个选项落到同一场景时会同时标注（上例的 skip 选择就是这样，
  差异在目标行写的 flag，不在场景）。

选项不在场景脚本里，而在 `flow_*` 的场景调用之间。所以正文里会把选项块
插在**第一个目标场景之前**——按阅读顺序，这就是前置场景结束、开始分支的位置：

```text
#### 【选项出现】flow_s1 L21

- 1. まなか → [S1_090](#s1_090)　目标行 L31（变量 0xA=0）
- 2. 結莉 → [S1_100](#s1_100)　目标行 L36（变量 0xA=1）
> dispatch 行 L38；选择后进入对应目标场景。

### s1_090 「なめなめって楽しいね」
来自 flow_s1 L21 选项 1（まなか）　·　697 行　·　[完整报告](s1_090.txt)
```

每个目标场景的标题下面还会写「来自 … 选项 N」，所以读到正文时既能知道
“这里出现过选项”，也能知道“这一节是从哪个选项来的”。

**选项走哪条已经解出来了**：见下面「选项 → 场景怎么解出来的」。

### 选项 → 场景怎么解出来的

菜单块之后紧跟一份 **dispatch**：

```text
E1 0 0  30 1 <target0>    ← 变量 0（选项结果）== 0 时跳到 target0
E1 0 1  30 1 <target1>    ← == 1 时跳到 target1
```

`0x30` 是条件跳转，`E1 <变量> <值>` 是比较；目标都是代码区内的偏移。
把 target 映射回 0x7F 行记录，再顺着该行找 `03 <场景名>`，就得到
「第 n 项 → 目标行 → 场景」。这条链在 4 作、2/3 选项菜单上都能对上，例如：

```text
Houkago  flow_s1 L21  まなか → L31 → S1_090   結莉 → L36 → S1_100
Houkago2 flow_s1_120  中に   → L20 → S1_120a  外に → L24 → S1_120b
Soushin0 flow_s1 L38  姫神七聖 → L48 → S1_130a  星月晶 → L52 → L53 S1_130b
```

4 作的每一组选项（含 3 选项菜单）都能落到具体场景，`_flow.tsv` 的
「场景」列没有空值。`_scenario.md` 里每个选择点是一张表：

```text
选择点行：L21（选项：まなか / 結莉）　·　dispatch 行：L38（比较选项结果并跳转）

| # | 选项 | 跳转偏移 | 跳转行（内容） | 场景（行） | 写入 |
| 1 | まなか | 0x284 | L31（变量 0xA=0） | S1_090（L32） | 0xA=0 |
| 2 | 結莉   | 0x318 | L36（变量 0xA=1） | S1_100（L37） | 0xA=1 |
```

- **选择点行** = 选项文本出现的行，括号里直接列选项；
- **dispatch 行** = 引擎比较结果并跳转的行；
- **跳转偏移 / 跳转行（内容）** = 编译后的目标地址、对应源码行，以及该行在做什么
  （调用场景 / 写变量）；
- **场景（行）** = 该路径随后调用的场景脚本。

`L` 是编译时写入 `.bcs` 的源码行号，文件里没有可对照的源码文本；行内容由工具
按记录还原，所以不用再去别处查行号。

选项写下的值也能读到：目标行里的 `00 <变量> 00 <值> 20` 是「变量 = 值」，
上面两个选项分别写 `0xA=0` / `0xA=1`。`3F <值> <变量>` 的语义还没证实，
不再混进主表。

### 还差什么

**BGI 的剧本层和系统层是两套字节码**：

| 层 | 文件 | 格式 | 解释器 |
|---|---|---|---|
| 剧本 | `.bcs`（`original/` 里无扩展名） | `BurikoCompiledScriptVer1.00`，dword 记录流 | 由 DSC 系统程序驱动 |
| 系统 | `system.arc` / `sysprg.arc` 里的 `*._bp` | `DSC FORMAT 1.00`，加密/压缩 | `Houkago.exe` 的 `funcs_466450[256]` VM |

`funcs_466450` 表里没有 `0x03` / `0x10`，说明它**不是**剧本解释器；它执行的是
`ipl._bp`、`scrsys._bp`、`scrdrv._bp`、`scrslct._bp` 这些系统程序。

目前**没解**的是：

- `3F <值> <变量>` 到底是调用还是写状态；
- 4 作里所有 `E1 ... 30 ...` 条件的变量都是 0（选项结果），也就是**没发现**
  「flag 再决定章节进入」的例子——这些 BGI 的选择是直接跳到不同场景；
- 若某作确实用 flag 控制章节，flag 的读操作和系统层语义可能要先解
  `*._bp` 的压缩/加密。

所以 `_flow.tsv` 现在给的是**可以复现的选项 → 目标行 → 场景 / 写入变量**；
`_conditions.tsv` 单独列出所有 `E1+30` 条件（当前 4 作均为选项结果）。

## 工具

## 工具

| 文件 | 作用 |
|---|---|
| `bgi_bcs.py` | 解包器：解析全部脚本，产出汇总 md / 纯文本 / 字符串表 / 单文件解析 |
| `bgi_vm.py` | 剧本记录流分析：识别菜单块、选项、菜单后的场景/跳转候选（由 `bgi_bcs.py` 调用） |
| `verify.py` | 三项核对：文件清单、字符串是否全被 `0x03` 引用、跨文件标签是否都有对应文件 |

纯标准库。

## 用法

从工作区根目录跑（推荐，路径显式，不依赖 cwd）：

```bash
cd A:/Galgame/_unpack-scenario
CFG=galtl/engines/bgi/config_soushinjutsu.json

G="操心術 系列/操心術０"
uv run --no-project python galtl/engines/bgi/bgi_bcs.py "$G/original" -o "$G/_unpacked" --config "$CFG"
uv run --no-project python galtl/engines/bgi/verify.py "$G/original" -o "$G/_verify.log"

G="操心術 系列/操心術∞"
uv run --no-project python galtl/engines/bgi/bgi_bcs.py "$G/original" -o "$G/_unpacked" --config "$CFG"
uv run --no-project python galtl/engines/bgi/verify.py "$G/original" -o "$G/_verify.log"
```

也可以进游戏目录跑，省掉 `-o`（默认 `./_unpacked`），但 `--config` 要给对路径：

```bash
cd "操心術 系列/操心術０"
uv run --no-project python galtl/engines/bgi/bgi_bcs.py --config galtl/engines/bgi/config_soushinjutsu.json
```

参数：

```
bgi_bcs.py [剧本目录] [-o 输出目录] [-t 标题] [-p 工程名] [--config 配置.json]
verify.py  [剧本目录] [-o 结论文件]
```

- `-t` 标题默认取剧本目录的上一级目录名（`...\操心術０\original` → `操心術０`），按游戏分目录放就自动对
- `-p` 工程名默认从剧本里的 include 全路径自动识别（正则 `\\([^\\/]+)\Script\`），读不到就留空

**游戏相关数据都在 `config_soushinjutsu.json`**（脚本里不写死）：

| 字段 | 作用 |
|---|---|
| `entry_name` / `flow_prefix` | 总入口脚本名、流程脚本前缀 |
| `scene_pattern` | 场景命名正则（`S1_010` / `EP1_020`…），决定章节分组与排序 |
| `extra_targets` | 不是文件、但会出现在流程跳转里的目标（`end` / `badend`…） |
| `notes` | 各脚本的一句话说明（`setupforgallery` = 回想标题表等） |

不传 `--config` 也能跑：场景识别退化为「名字是否是输入目录里的文件」，不分组，注释为空。

## 产物

```
_unpacked/
├─ _scenario.md    汇总：章节结构 + 选项与跳转 + 目录 + 每场景全文（带说话人）  ← 阅读用这份
├─ _flow.tsv       选项→跳转平表：选择点行 / dispatch行 / 选项 / 跳转偏移 / 跳转行(内容) / 场景
├─ _conditions.tsv E1+30 条件表：变量 / 值 / 目标行 / 后续场景
├─ _strings.tsv    字符串清单，含偏移与引用次数
└─ <名称>.txt      每个脚本的完整解析（字符串池 + 引用序列 + 源码行号）
```

选项与跳转在 `_scenario.md` 里单独一节（`## 选项与跳转`），`_flow.tsv` 是同一份
数据的平表。已识别 dispatch 时写的是解码结果；没有 dispatch 的旧格式退回「候选」。

以前还会额外写一份 `_scenario.txt`（纯文本串烧），内容与 `_scenario.md` 重复，已取消。

`verify.py` 把结论写到 `_verify.log`，三项全绿才算解干净。

## 注意

- 剧本目录里的文件**没有扩展名**，直接从 `.arc` 解包出来的，别改名。
- 说话人名会随每句重复出现；主角独白与叙述本来就没名字，不是漏解析。
- 工程名识别只对 `main` / `flow_*` 这类流程文件有效（只有它们写全路径），
  普通场景里是短名（`EP1_010.bss`）——所以脚本按 `main → flow_* → 其余` 的顺序扫，找到即停。

## 译文回写与封包（galtl 外挂）

| 文件 | 作用 |
|---|---|
| `engine.py` | `BgiEngine`：detect / unpack / extract / inject / repack / verify |
| `bgi_inject.py` | 重建字符串池，改写所有 `0x03 <偏移>`；代码区长度不变，跳转偏移不用动 |
| `bgi_arc.py` | `.arc` 读写（`PackFile    ` 32 字节条目 / `BURIKO ARC20` 128 字节条目），也可命令行 `x` / `c` |

- 条目 ID = `脚本名#池内偏移`（十六进制）。同一个串（例如反复出现的说话人名）只出一条，译一次全部生效。
  `meta.role`：`name` / `dialogue` / `other`；`other` 可能是选项、UI，也可能是参数（窗口位置「中」等），确认用途再译。
- `repack` 默认输出**散文件**：引擎会优先读游戏根目录里的同名文件，直接丢进去就生效，不必重封包。
  `options.repack = "arc"` 时重建整个 `.arc`（未改的条目按原字节保留，改过的脚本以不压缩形式写入）。
- `bgi_res.py`：`DSC FORMAT 1.00` 解压（`.arc` 里压缩的脚本 `unpack` 会自动解开）、
  `CompressedBG___` v1 与无标头 BGI 位图转 PNG、`bw  ` 语音剥头成 OGG。CompressedBG v2（DCT）未支持。
  纯 Python，800×600×32 的 CBG 约 0.5 秒，`resource()` 转好会缓存在 `work_dir/res/`。

### 预览（`Entry.meta` 的 voice / bg / sprites）

各作的指令名不同，靠 `options.preview` 设定；没设就不填，不猜：

```json
{"preview": {"voice": ["PlayVoice"], "bg": ["BgLoad"], "sprite": ["CgLoad"], "sprite_clear": ["CgClear"]}}
```

`["指令", n]` 表示参数取指令前第 n 个字串引用（空字串也算一个位置），只写指令名等于 n=1；每句台词在
`message` 处记下当时的语音、背景、立绘（由后往前）。指令名可以从 `bgi_bcs.py` 产出的 `<脚本>.txt` 引用序列里找。

立绘档名通常由多个参数拼成，用 `preview.stand` 描述（规则来自游戏 `avgsystem` 脚本里该函式的字节码，
放課後催眠倶樂部的设定见 `config_houkago.json`）：

| 键 | 意思 |
|---|---|
| `cmd` / `args` | 指令名、它前面属于它的字串参数个数 |
| `key` | 角色参数的位置 |
| `name` | 档名样板，`{n}` 为第 n 个参数 |
| `map` / `default` | 参数值替换（如 远近 中→0）、空白时的预设 |
| `keep` | 空白时沿用该角色上一次的值（退场后也保留） |
| `exit_if_empty` / `clear_if_empty` | 该参数空白＝角色退场／全部退场 |
| `x` | `{"arg": 位置参数, "offsets": {位置: 相对画面中央的水平位移}}`；设了它且 `preview.screen` 有值时，`sprites` 每项为 `{"name", "x", "y"}`（左上角，游戏解析度像素） |

`preview.screen` 为游戏解析度 `[宽, 高]`，同时填进每句的 `meta.screen`。立绘水平置中再加位移；**垂直为推定**（脚底贴齐下缘，
放課後的立绘 610 高、画面 600 高，所以 y = -10），avgsystem 只看得到水平位移，需拿游戏截图对照确认。

### 中文显示

见 [CHINESE_DISPLAY.md](CHINESE_DISPLAY.md)：方案 A（CP932 借字表，已实作：`make_charmap` 自动产生、
`inject` 自动套用、`verify` 列出缺字、`charmap_table` 输出字型重制表）与方案 C（SJIS 隧道＋注入 DLL，设计与调查）。
GBK 改 exe 的做法每作要逆向，不列为主线。

### 真实游戏验证（2026-12-09，放課後催眠倶樂部）

| 项目 | 结果 |
|---|---|
| `.arc` 索引 / 读写 | 15 个封包（全为 PackFile）读回再写出逐字节一致 |
| DSC 解压 | 脚本 40 个（data01110 / data01990）、sysgrp 位图均正确解出 |
| 抽取 | 40 脚本、6,562 条（台词 6,327、名字 113、其他 122）；原工具统计 9,373 行 / 31 场景标签与 README 一致 |
| 往返 | 不改译文时 40 个脚本逐字节一致，`verify` 无问题（修正了空字串引用，见下） |
| 图片 | CompressedBG v1 全部可解（背景 800×600、立绘 651×610 等），sysgrp 为 DSC 包的原始位图 |
| 语音 | `bw  ` 剥头后为结构完整的 Ogg Vorbis |
| 预览 | `config_houkago.json` 的 `preview`：台词 6,327 条 bg 填充 100%、voice 34%（有配音的句子全数对上）、立绘 30%（2,728 个立绘引用 100% 对得到档案） |

修正：`message(语音, 名字, 正文)` 的语音与名字常是**空字串**，也被 `0x03` 引用。旧版回写会挪动它们的偏移，
现在 `parse` 另给 `erefs`，`inject` 一并改写。

**未验证**：游戏能否正确执行回写后的脚本（这里不能跑 Windows 游戏）、重建 `.arc` 时未压缩的脚本引擎是否接受、
CompressedBG v2、BSE 加密。

### 在 Windows 上实测

1. 先备份整个游戏资料夹。
2. 在工具里改一句台词（例如第一章开头），执行回写与输出（`repack` 默认散档）。
3. 把输出资料夹里的无扩展名脚本档（例如 `s1_010`）复制到游戏根目录（与 `Houkago.exe` 同层）。
4. 启动游戏、开新游戏，看改过的句子是否显示、前后台词与语音是否正常、选项能否正常进入分支。
5. 再试 `.arc` 模式：删掉第 3 步的散档，用输出的 `data01990.arc` 覆盖原档后重复第 4 步。
6. 回报：是否正常、有无乱码或当掉；有问题时附上改了哪一句（条目 ID）。

合成数据测试见 `tests/test_bgi.py`；设环境变量 `BGI_GAME_DIR=<游戏资料夹>` 会多跑一项真实游戏往返测试。
