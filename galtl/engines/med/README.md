# med — DxLib MED / Fudegaki（`MDE0`）

## 用在哪

| 游戏 | 输入 | 加密密钥 | 规模 |
|---|---|---|---|
| サイミンＺ | `original/`（94 个无扩展名脚本，从 `md_scr.med` 解出） | `saiminz201411` | 94 脚本 / 25,923 条正文 / 27 个选项 |

同族的 SILKY'S `催眠術３/４` 也是 `MDE0` + 同样的 16 字节脚本头，只是容器条目
字段和密钥按作不同；换游戏时复制一份 `config_<slug>.json` 改 key 即可。

## 格式特征

`md_scr.med` 是 DxLib 资源库（magic `MDE0`，条目**未压缩**），条目直接就是脚本：

```
0x00  u32 total_size      = 文件长度 - 0x10
0x04  u32 code_len
0x08  u16 string_count
0x0A  u16 label_count
0x10  code[code_len]
      u16 label_offsets[label_count]
      string_count 个 NUL 结尾 CP932 字符串
      label_count 个 NUL 结尾标签名
```

### 加密（Fudegaki）

从 `0x10` 开始逐字节：

```c
for (i = 0x10; i < size; ++i)
    data[i] += key[i % strlen(key)];
```

- `i` 是**文件绝对偏移**，不是 body 内偏移（差 0x10 会让解密结果全错）。
- key 在 `SAIMINZ.EXE` 里，是字符串 `"saiminz201411"`（13 字节）。
  这是通过 IDA 定位加载函数 `sub_40C66C` 得到的，和 GARbro 的
  `GameRes.Formats.DxLib.FudegakiEncryption` 实现完全一致。
- 校验：`dword0 + 0x10 == 文件长度`。

### 指令格式

代码区是变长指令流，每条指令：

```
u16 行号 | u8 A | u8 opcode | (A-1) 字节操作数
```

代码区末尾单独一个 `0x00` 终止字节。已确认的 opcode：

| opcode | 操作数 | 含义 |
|---|---|---|
| `0x01` | u16 字符串索引 | 显示正文 |
| `0x0D` | s16 字符串索引 | 设置说话人（`0xFFFF` = 清空） |
| `0x14` | u16 字符串索引 | 语音 ID（`TUB_0001` 等） |
| `0x0A` | u16 字符串索引 + 固定尾 `00 00 F5 00 00 FF` | 选项文本 |
| `0x1B` | u16 字符串索引 | 跳转目标脚本（跟在 `0x0A` 后面） |
| `0x10` | u8 子命令 + u16 字符串索引 | 背景 / CG / 立绘等演出 |
| `0x03` | — | 空操作 / 换行 |

说话人 `0x0D` 和语音 `0x14` 只对**紧跟的下一句正文**生效，显示后清空。
这样旁白不会继承上一句的角色名，说话人不需要再猜。

### 选项

`0x0A`（选项文本）→（可选 `0x06` 选项序号）→ `0x1B`（跳转目标）。
连续的选项事件归为同一组，直接得到「选项 → 脚本」。

## 工具

`med.py`，纯标准库。

```bash
cd A:/Galgame/_unpack-scenario
uv run --no-project python galtl/engines/med/med.py "サイミンＺ/original" \
    -o "サイミンＺ/_unpacked" --config galtl/engines/med/config_saiminz.json
```

参数：

```
med.py [剧本目录] [-o 输出目录] [-t 标题] --config 配置.json
```

- 剧本目录默认 `./original`，输出默认 `./_unpacked`；
- `--config` 必须给，且必须含 `key`；`notes` 字段用来给系统脚本加说明。

## 产物

```
_unpacked/
├─ _scenario.md    汇总：文件索引 + 选项一览 + 每文件正文（阅读/翻译用这份）
├─ _strings.tsv    全字符串清单：file / index / kind / text
└─ <脚本名>.txt    单文件明细：每条字符串的类型与文本 + 选项组
```

正文里的处理：

- `[~　み]美` 这类**注音标记已去掉**，只留汉字；
- 正文顺序、说话人、语音、选项都由代码区还原，不再按字符串池顺序猜；
- 资源名（`BG11_0`、`04HE1_010`）、语音 ID 和注释在 `_scenario.md` 里过滤，
  `_strings.tsv` 里全部保留，类型标为 `resource` / `voice` / `comment` 等。

## 注意

- 密钥属于游戏数据，不进脚本；不同作品换 `config_<slug>.json`。
- 代码区末字节 `0x00` 是终止符，指令解析会在它前面停止。
- 少数 opcode 语义尚未逐个确认（`0x06`、`0x09`、`0x20`、`0x3F` 等控制流），
  但不影响正文、说话人和 `0x0A→0x1B` 选项的提取。
