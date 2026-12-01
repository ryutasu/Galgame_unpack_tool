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
代码区       u32 指令流，指令结尾 0xF9 0xF4
字符串池     CP932 明文，\0 结尾
```

指令：

| 字节 | 含义 |
|---|---|
| `0x7F <str> <line>` | 行号信息（`<str>` 是字符串池基址，`<line>` 是源码行号） |
| `0x03 <str>` | 引用字符串池里的一个字符串 |
| `0xF9 0xF4` | 代码区结束 / 字符串池开始 |

台词还原：每条正文都是「push 说话人名 → push 正文 → call message」，名字会被重复引用。
按引用顺序走，用**后一条引用**判定类型：

```
text -> message               旁白 / 无名字的台词
name(text) -> text -> message 带说话人的台词
其他                          参数（窗口位置「中」、人名注册等），丢弃
```

## 章节结构表怎么读

`_scenario.md` 开头的流程表按**指令流引用顺序**列出，带源码行号：

```text
L10   S1_010                                  ← 场景调用
L38   選択肢  姫神七聖を狙う ／ 星月晶を狙う     ← 同一行多个文本 = 一次选择
L48   S1_130a                                 ← 选择之后不同行上的调用 = 可能的分支
L53   S1_130b
```

- `提示` = 该文本后面紧跟 `message` 命令，是选项前的提示语，不是选项
- `選択肢` = 同一源码行出现多个文本，用 `／` 连起来
- 同一个场景名在不同行重复出现（如 `L58` / `L65` 都是 `flow_S2`），通常是 if/else 两条路各自调用

**能看出「有哪些分支」，看不出「哪个选项走哪条」**：BGI 的条件跳转指令还没解码，
现在只解到字符串引用这一层。要精确到「选 A → 走 S1_130a」，得把指令流完整解码（opcode 表）。

### 为什么选项分支解不出来

BGI 编译脚本是按 4 字节对齐的字节码，但**只有字符串相关的三种指令被解了**：

| 字节 | 长度 | 已知含义 |
|---|---|---|
| `0x7F` | 12 | 源码行号标记 |
| `0x03` | 8 | push 字符串池里的一个串 |
| `0xF9 0xF4` | — | 代码区结束 / 字符串池开始 |

选项在字节码里大概是：

```text
push "まなか"          ← 0x03 + 字符串偏移
<菜单/序号指令 0x09…>   ← 未解码
push "結莉"
<菜单/序号指令 0x09…>   ← 未解码
… 比较 / 跳转（0x3F、0x20、0xE0、0xE1…） ← 未解码
L32: push "S1_090" + call
```

- 选项文本本身是普通字符串，工具能列出来；
- 但「选第几个 → 走到哪个偏移」这一步在**未解码的菜单/比较/跳转 opcode** 里，
  字符串引用顺序只能给出「选择之后出现过哪些场景」，给不出映射；
- 另外，Houkago 这类流程里，选择之后常常是**顺序调用**一串场景（S1_090 → S1_100 …），
  选择结果更可能是写进一个 flag，由场景内部再判断——这种情况下流程表本身就没有
  「选项→分支」的边，得连场景里的条件判断一起解。

要补上，需要一份 BGI VM 的 opcode 表（或对游戏 exe 的 VM 做逆向）；这不是字符串
层工具能顺手完成的。当前产物把「选项组」和「选择后出现的场景调用」都列出来了，
足以定位需要人工确认的位置。

## 工具

| 文件 | 作用 |
|---|---|
| `bgi_bcs.py` | 解包器：解析全部脚本，产出汇总 md / 纯文本 / 字符串表 / 单文件解析 |
| `verify.py` | 三项核对：文件清单、字符串是否全被 `0x03` 引用、跨文件标签是否都有对应文件 |

纯标准库。

## 用法

从工作区根目录跑（推荐，路径显式，不依赖 cwd）：

```bash
cd A:/Galgame/_unpack-scenario
CFG=tool/bgi/config_soushinjutsu.json

G="操心術 系列/操心術０"
uv run --no-project python tool/bgi/bgi_bcs.py "$G/original" -o "$G/_unpacked" --config "$CFG"
uv run --no-project python tool/bgi/verify.py "$G/original" -o "$G/_verify.log"

G="操心術 系列/操心術∞"
uv run --no-project python tool/bgi/bgi_bcs.py "$G/original" -o "$G/_unpacked" --config "$CFG"
uv run --no-project python tool/bgi/verify.py "$G/original" -o "$G/_verify.log"
```

也可以进游戏目录跑，省掉 `-o`（默认 `./_unpacked`），但 `--config` 要给对路径：

```bash
cd "操心術 系列/操心術０"
uv run --no-project python ../../tool/bgi/bgi_bcs.py --config ../../tool/bgi/config_soushinjutsu.json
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
├─ _scenario.md    汇总：章节结构 + 目录 + 每场景全文（带说话人）  ← 阅读用这份
├─ _strings.tsv    字符串清单，含偏移与引用次数
└─ <名称>.txt      每个脚本的完整解析（字符串池 + 引用序列 + 源码行号）
```

以前还会额外写一份 `_scenario.txt`（纯文本串烧），内容与 `_scenario.md` 重复，已取消。

`verify.py` 把结论写到 `_verify.log`，三项全绿才算解干净。

## 注意

- 剧本目录里的文件**没有扩展名**，直接从 `.arc` 解包出来的，别改名。
- 说话人名会随每句重复出现；主角独白与叙述本来就没名字，不是漏解析。
- 工程名识别只对 `main` / `flow_*` 这类流程文件有效（只有它们写全路径），
  普通场景里是短名（`EP1_010.bss`）——所以脚本按 `main → flow_* → 其余` 的顺序扫，找到即停。
