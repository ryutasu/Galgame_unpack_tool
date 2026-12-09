# yuris — YU-RIS 引擎（`.ybn` / `.ypf`）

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
