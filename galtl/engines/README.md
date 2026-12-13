# galtl/engines/ — 剧本提取工具

按**引擎 / 文件格式**分目录存一份，多个游戏共用；游戏目录里只写「怎么调用」。
新增游戏先看这里的表，能对上一个就直接用现成工具，别再往游戏目录里拷脚本。

| 目录 | 引擎 / 格式 | 工具 | 服务的游戏 |
|---|---|---|---|
| [`yuris/`](yuris/) | YU-RIS，`.ybn` / `.ypf`（YSTB 字节码） | `engine.py`（GUI 引擎 `yuris`）、`ypf.py`、`ybn.py`；舊 `decompile_yuris.py`、`extract_text.py` | 催眠委員長、M.C.催眠研究 Case六花 / Case真志保 |
| [`unity_dsm/`](unity_dsm/) | Unity 自製 KAG 风格脚本，`GameMaterial/data.dsm`（AES＋base64） | `engine.py`（GUI 引擎 `unity_dsm`）、`config_saiminswitch.json` | 催眠スイッチ |
| [`majiro/`](majiro/) | Majiro，MajiroArcV3 `.arc` + `.mjo`（加解密字节码） | `engine.py`（GUI 引擎 `majiro`）、`arc.py`、`mjo_lib.py`、`extract.py`、`inspect_mjo.py` | 3つの催眠 |
| [`kirikiri/`](kirikiri/) | KiriKiri2 / KiriKiriZ，XP3（含 tpm XOR 滤镜）+ KAG `.ks` | `engine.py`（GUI 引擎 `kirikiri`）、`xp3.py`、`config_<slug>.json` | 催眠日記、操心術+ |
| [`bgi/`](bgi/) | BGI / Ethornell，`BurikoCompiledScriptVer1.00`（`.arc` 解包后无扩展名） | `engine.py`（GUI 引擎 `bgi`）、`bgi_arc.py`、`bgi_res.py` | 操心術０、操心術∞、放課後催眠倶樂部 1/2 |
| [`qlie/`](qlie/) | QLIE，`GameData/*.pack`（FilePackVer3.0 加密封包）+ CP932 `.s` | `pack.py`、`engine.py`（GUI 引擎 `qlie`） | 放課後催眠倶樂部3、催眠実験、催眠遊戯 |
| [`topcat/`](topcat/) | TOPCAT，TCD3 `.TCD` + `.TCT`（LZ＋位元旋轉的 token 腳本） | `engine.py`（GUI 引擎 `topcat`）、`tcd.py`、`script.py`；舊 `tct_script.py` | 操心術３ |
| [`lcse/`](lcse/) | LC-ScriptEngine / Nexton LikeC，资料档＋`.lst` + `.SNX` | `engine.py`（GUI 引擎 `lcse`）、`lst.py`、`snx.py`、`lcse.py` | 大催眠 |
| [`med/`](med/) | DxLib MED（`MDE0`，Fudegaki 加密），无扩展名 | `med.py`、`config_saiminz.json` | サイミンＺ |
| [`emote/`](emote/) | PSB 容器（`PSB\0`，KiriKiri 的 psbfile.dll / Emote 系） | `extract_scn_text.py`（外部 FreeMote Toolkit，`--freemote` 指定路径，来源见下表） | 発情スイッチ |

## 外部工具与来源

工具本体都不入库，按参数/环境变量指路。下表是本项目依赖的外部工具；标「一次」的
只在当初解包时用过，日常跑脚本不需要。

| 工具 | 用途 | 用在哪 | 来源 | 说明 |
|---|---|---|---|---|
| yuri | YU-RIS `.ybn` 反编译 | `yuris/decompile_yuris.py` | <https://github.com/shimamura-sakura/yuri> | 需 Python 3.13；当前用 commit `183b85e`；无 LICENSE，再分发前问作者 |
| FreeMote Toolkit | `PsbDecompile.exe`（PSB→JSON）、`PsBuild.exe`（JSON→PSB） | `emote/extract_scn_text.py`（`--freemote`） | <https://github.com/UlyssesWu/FreeMote> | MIT；v4.9.0；需 .NET Framework 4.8，exe 旁的 `lib/` 不能少 |
| KrkrDump | KiriKiri 运行时 dump，绕过 XP3 加密/滤波 | `kirikiri/` 取样、`発情スイッチ` 的 XP3 层（均一次） | <https://github.com/crskycode/KrkrDump> | v1.5（催眠日記取样用 v1.4）；注入式；dll 位数要跟游戏 exe 一致 |
| GARbro-Mod | 上游容器解包（`.lst`、`.med` 等） | `lcse/`、`med/` 等输入准备（人工前置） | <https://github.com/crskycode/GARbro> | v1.0.2.3；crskycode 的 Mod 分支，上游为 morkt/GARbro（MIT）；需 .NET Framework 4.7.2+；不由脚本调用 |

## 通用约定

- 命令都从工作区根目录 `A:/Galgame/_unpack-scenario/` 发起，输入输出用显式路径，不依赖当前目录。
- 第三方依赖全部放在仓库外，来源见上表；其余七套纯标准库，系统 Python 即可跑
  （`emote/` 调的是外部程序 FreeMote，不是 Python 包）。
- 外部程序都用参数/环境变量指路：yuri 用 `YURI_HOME` / `--yuri`，FreeMote 用 `--freemote`；
  KrkrDump、GARbro-Mod 是人工前置，不由脚本调用。
- 每个子目录的 README 写明：格式特征、参数、产物、踩过的坑。
- **游戏相关数据一律不进脚本**：能从事物文件推的现推（文件名、顺序、跳转目标），
  推不出的放同目录的 `config_<slug>.json`，用 `--config` 传入。
  现有的：`majiro/config_3tsunosaimin.json`（章节顺序/函数哈希）、
  `bgi/config_*.json`（GUI 选用的游戏名与备注）、
  `kirikiri/config_saiminnikki.json`（KAG 巨集）、`lcse/config_daisaimin.json`（脚本注释）、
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
| `.s` / `.ks`（未加密） | CP932 文本脚本 | 操心術 外伝、催眠実験、催眠演舞、催眠遊戯、操心術＋ 等（放課後催眠倶樂部3 的 `.s` 在加密封包內，见 `qlie/`） |
| `.txt` | 已解包成品 | 操心術２＋ 等 |
