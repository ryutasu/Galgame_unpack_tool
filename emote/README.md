# emote — PSB 容器（Emote/M2 psbfile 格式）

## 用在哪

| 游戏 | 输入 | 说明 |
|---|---|---|
| 発情スイッチ ～美姉妹が催眠術に堕ちた先～ | `scn/*.scn`（60 份） | KiriKiri2 外壳（xp3 归档 + KAG），但剧本是 PSB 容器，由 `psbfile.dll` 插件读取 |

文件特征：文件头 `50 53 42 00`（`PSB\0`），本作版本 2。**不是**加密 PSB（MDF 头），
FreeMote 直接可读。FreeMote 自己也把这类识别为 `PsbType: "Scn"`。

## 外部工具（不随本目录分发）

| 项 | 值 |
|---|---|
| 工具 | FreeMote Toolkit —— `PsbDecompile.exe`（PSB→JSON，提取用）、`PsBuild.exe`（JSON→PSB，改台词打回时用） |
| 来源 | https://github.com/UlyssesWu/FreeMote （Ulysses，MIT，附 `FreeMote.LICENSE.txt`） |
| 本机现存 | `E:\Software\galgame\Ulysses-FreeMoteToolkit-v4.9.0\`（v4.9.0，.NET Framework 4.8） |
| 依赖 | exe 同目录必须有 `lib/`（其 `.exe.config` 里 `probing privatePath="lib"`），别把 exe 单独拷走 |

用 `extract_scn_text.py` 的 `--freemote` 把解压根目录手动传进来即可，二进制不进本仓库：

```bash
cd A:/Galgame/_unpack-scenario

# 一条龙: scn/ 没反编译过时自动调 PsbDecompile（也可用 --scn-dir/--json-dir 换位置）
python tool/emote/extract_scn_text.py "発情スイッチ ～美姉妹が催眠術に堕ちた先～" \
    --freemote "E:/Software/galgame/Ulysses-FreeMoteToolkit-v4.9.0"

# _json/ 已存在时不需要 --freemote，直接提取
python tool/emote/extract_scn_text.py "発情スイッチ ～美姉妹が催眠術に堕ちた先～"
```

想分两步手动跑也行：

```bash
"E:/Software/galgame/Ulysses-FreeMoteToolkit-v4.9.0/PsbDecompile.exe" \
    "発情スイッチ ～美姉妹が催眠術に堕ちた先～/scn" -o "発情スイッチ ～美姉妹が催眠術に堕ちた先～/_json"
python tool/emote/extract_scn_text.py "発情スイッチ ～美姉妹が催眠術に堕ちた先～"
```

`EmtConvert/EmtMake/FreeMoteViewer` 是 Emote 动画/预览用的，剧本场景用不上；
加密 PSB（MDF 头）FreeMote 也能解，本作用不到。

参数：`--json-dir` / `--scn-dir` / `--out` 改输入输出；`--no-tsv` 跳过 TSV。
产物（`script_text/`）：`_scenario.md` 汇总正文（按共通→萌→さき→鬼畜路由分组，
含【选项】和目标标签）、`_strings.tsv`（file/scene/idx/speaker/voice/text）、
`<文件名>.txt` 单文件明细。

## 本作 JSON 的结构（PsbDecompile 产物）

```jsonc
{
  "hash": "...", "name": "a001.txt",
  "outlines": [],
  "scenes": [                      // 按源文件段落顺序
    {
      "label": "*start",           // 段落标签
      "texts": [                   // ★台词都在这，顺序=显示顺序
        ["幻夜", " ", "「……」", [{"voice":"gy0000",...}], 192, {...env...}]
      //  [0]说话人(旁白=None) [1]分隔 [2]正文 [3]语音列表|None [4]字号 [5]演出环境
      //  有些条目到 [8]：游戏自己生成的去标签副本（[7]ruby留假名，[8]留汉字）
      ],
      "lines": [...],              // 指令流（envupdate/quake/... 演出指令，含 seladd）
      "nexts": [{"storage":"a001.txt","target":"*dummy1"}],  // 链到下一段落/下一文件
      "jumplabels": {"*replay_H01": 43},   // H 场景回放入口，不是选项
      "firstLine": 0, "spCount": 435, "title": ""
    }
  ]
}
```

要点：

- **`texts` 数组本身就是完整的显示顺序**，不用去 `lines` 里重建流程。
  `scenelist.json`（同在 `_json/`）按 (storage, target) 登记 textCount 可交叉核对；
  注意它把编译时被拆开的 `*start`+`*dummy1` 合并计数、把选项菜单计 1 条，逐场景对不上是正常的。
- **选项**：`*dummyselect1` 场景，texts 为空，选项文本在 `scenelist.json` 对应条目的
  `selects`（`text` + `target`），兜底也可以从 `lines` 里的 `[seladd text=.. target=..]` 抠。
- 跨文件衔接走 `nexts`（如 a010 → d001/m001/s001 三分支）。

## 文本内标签（提取时清洗）

| 写法 | 含义 | 处理 |
|---|---|---|
| `[きり]桐` | ruby 注音（假名在前，紧跟被注音的汉字） | 去括号留汉字（游戏 [8] 副本同样处理） |
| `[・]学[・]生` | 逐字 ruby | 同上 |
| `%p-1;` `%p;` | 等待 | 删 |
| `%fＭＳ ゴシック;` `%fuser;` | 字体切换 | 删 |
| `\k` | 字距微调 | 删 |
| `\n` | 窗口内强制换行 | 游戏的 [8] 副本直接删掉（阅读历史重新折行），提取时保留为真实换行 |

`extract_scn_text.py` 的清洗结果会拿全部 281 个 [8] 副本做逐字校验，当前 100% 一致。

## 踩过的坑

- exe 名是 **PsBuild**（不是 PsbBuild）。
- `.resx.json` 是 FreeMote 的元数据（PsbVersion/PsbType），每份 PSB 配一个，留着无害。
- scenelist.json 的 `textCount` ≠ JSON 场景的 texts 数，是编译拆场景造成的（见上），别拿它当校验硬标准；
  拿它**按文件求和**对账才是稳的（本作 57 个剧本文件全部对上）。
- `runLine`/`runLineStr`（selects 里）是**源 .ks 的行号和原文**，不是编译后 lines 的下标，别拿去定位。
- 该格式虽然叫 PSB，但走的是 kirikiri 插件 `psbfile.dll`（M2 系），
  归档层面仍是 XP3——xp3 解包和 PSB 反编译是**两步独立操作**。
