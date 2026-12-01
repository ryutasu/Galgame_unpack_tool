# tool/ — 剧本提取工具

按**引擎 / 文件格式**分目录存一份，多个游戏共用；游戏目录里只写「怎么调用」。
新增游戏先看这里的表，能对上一个就直接用现成工具，别再往游戏目录里拷脚本。

| 目录 | 引擎 / 格式 | 工具 | 服务的游戏 |
|---|---|---|---|
| [`yu-ris/`](yu-ris/) | YU-RIS，`.ybn` / `.ypf`（YSTB 字节码） | `decompile_yuris.py`、`extract_text.py` | 催眠委員長、M.C.催眠研究 Case六花 / Case真志保 |
| [`majiro/`](majiro/) | Majiro，`.mjo`（加解密字节码） | `extract.py`、`mjo_lib.py`、`inspect_mjo.py` | 3つの催眠 |
| [`kirikiri/`](kirikiri/) | KiriKiri2，加密 `.ks` | `decrypt_ks.py`、`convert_ks.py`、`key_<slug>.json`（按作登记） | 催眠日記 |
| [`bgi/`](bgi/) | BGI / Ethornell，`BurikoCompiledScriptVer1.00`（`.arc` 解包后无扩展名） | `bgi_bcs.py`、`verify.py` | 操心術０、操心術∞、放課後催眠倶樂部 1/2 |
| [`topcat/`](topcat/) | TOPCAT，`.TCT` | `tct_script.py` | 操心術３ |
| [`lcse/`](lcse/) | LC-ScriptEngine / Nexton LikeC，`.SNX` | `lcse.py` | 大催眠 |
| [`med/`](med/) | DxLib MED（`MDE0`，Fudegaki 加密），无扩展名 | `med.py`、`config_saiminz.json` | サイミンＺ |
| [`emote/`](emote/) | PSB 容器（`PSB\0`，KiriKiri 的 psbfile.dll / Emote 系） | `extract_scn_text.py`（外部 FreeMote Toolkit，`--freemote` 指定路径，来源见其 README） | 発情スイッチ |

## 通用约定

- 命令都从工作区根目录 `A:/Galgame/_unpack-scenario/` 发起，输入输出用显式路径，不依赖当前目录。
- **只有 `yu-ris/` 需要第三方依赖，且全部放在仓库外**：yuri 反编译器（clone 到如
  `E:\Software\galgame\yuri`，用 `YURI_HOME` / `--yuri` 指定）+ Python 3.13 与
  `murmurhash2` / `xor_cipher` / `deflate`（用 `uv run --with` 或外部 venv）。
  其余七套纯标准库，系统 Python 或 `uv run --no-project python` 都能跑
  （`emote/` 用的 FreeMote 是外部程序，不是 Python 依赖）。
- **外部图形工具不入库**，登记来源、用参数指路：`emote/` 用到的 FreeMote Toolkit
  （https://github.com/UlyssesWu/FreeMote ，需 .NET Framework 4.8）通过 `--freemote` 传解压根目录，
  本机现存的解压副本写在 `emote/README.md`。
- 每个子目录的 README 写明：格式特征、参数、产物、踩过的坑。
- **游戏相关数据一律不进脚本**：能从事物文件推的现推（文件名、顺序、跳转目标），
  推不出的放同目录的 `config_<slug>.json`，用 `--config` 传入。
  现有的：`majiro/config_3tsunosaimin.json`（章节顺序/函数哈希）、
  `bgi/config_soushinjutsu.json`（命名约定/脚本注释）、`bgi/config_houkago.json`、
  `kirikiri/key_saiminnikki.json`（密钥表）、`lcse/config_daisaimin.json`（脚本注释）、
  `med/config_saiminz.json`（Fudegaki 密钥）。
- **产物文件名一律 ASCII**，游戏名、章节名这类中文（日文）只出现在文件内容里：

  | 角色 | 命名 | 摆放 |
  |---|---|---|
  | 汇总正文 | `_scenario.md` | **和单章正文同目录**（bgi / topcat 平铺，majiro 在 `script/` 里） |
  | 索引 / 清单 | `_strings.tsv`、`_dialogue.txt`（`--tsv` 时） | 与汇总同层 |
  | 选项块平表 | `_flow.tsv`、`_conditions.tsv`（bgi：选项→场景 / 条件跳转） | 与汇总同层 |
  | 单脚本明细 | `<原文件名>.txt` | 汇总旁边 |

- 原始输入（`ysbin/`、`original/`、`_encrypted_orig/`、`TXT/` 等）留在游戏目录，工具只读不写。

## 不在本目录的格式

下面这些在仓库里已经是**可直接阅读的明文**，不需要工具：

| 后缀 | 说明 | 出现在 |
|---|---|---|
| `.s` / `.ks`（未加密） | CP932 文本脚本 | 操心術 外伝、催眠実験、催眠演舞、催眠遊戯、操心術＋、放課後催眠倶樂部3 等 |
| `.txt` | 已解包成品 | 操心術２＋ 等 |
