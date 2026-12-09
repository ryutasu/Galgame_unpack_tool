# lcse — LC-ScriptEngine / Nexton LikeC（`.SNX`）

## 用在哪

| 游戏 | 输入 | 规模 |
|---|---|---|
| 大催眠 | `original/*.SNX`（304 个，从 `lcsebody1` + `.lst` 解出） | 303 个可解析 / 29,234 条消息 / 157 个选项 |

引擎标识来自 `lcsebody.exe`（`LC-ScriptEngine ver1.0` / `Nexton LikeCScriptEngine`）；
GARbro 里对应 `GameRes.Formats.Nexton.LstOpener`（Tag `LST`，只负责解包 `.lst` 容器，
不解析 `.SNX`）。

## 格式特征

```
0x00  u32 func_count     指令条数
0x04  u32 text_len       文本区长度
0x08  func_count × 12 字节：{ u32 op, u32 arg1, u32 arg2 }
      文本区：重复 { u32 len(含结尾 NUL), CP932 bytes }
```

校验：`8 + func_count*12 + text_len == 文件长度`。

### 指令（已确认部分）

| 指令 | 含义 |
|---|---|
| `0x11 arg1=2 arg2=off` | push 文本区 offset=`off` 的字符串 |
| `0x11 arg1=0 arg2=n` | push 整数（消息 ID、语音编号等） |
| `0x0D arg1=44` | 显示消息（之前 push 的文本就是正文） |
| `0x0D arg1=93` | 选项菜单条目（`ChoiceMenuReady`） |
| `0x0D` 其它 arg1 | 背景 / BGM / 立绘 / 场景调用等，工具忽略 |
| `0x0F/0x0C/0x08/0x15/0x10/0x07/0x0A` | 控制、跳转、演出；只用到 `0x0F` 的 arg1 当源码行号 |

### 文本串

```
说话人名（可空） + 0x01 + 正文 + 0x02 + 0x03 + 0x00
```

- `0x01` 前是说话人名，空 = 旁白；
- `0x02` / `0x03` 是消息结束标记，工具会剥离；
- 正文里的控制字节（如 `0x04` + 4 字节变量）会转成 `<XX>`。

### 选项

`0x0D 93` 之前 push 的字符串就是菜单条目，格式同样是「前缀 + 0x01 + 显示文本」。
大催眠里前缀是菜单分组名：

- `DAYCOUNT.SNX`：`一日目` … `十五日目`，每天 9 个行动；
- `_ROOT.SNX`：`エンディング` / `？？日目`；
- `_TITLE.SNX`：`第一章` … `最終章` / `アフター`。

工具按 `0x01` 前的前缀分组，并把同组选项列在一起。

## 工具

`lcse.py`，纯标准库。

```bash
cd A:/Galgame/_unpack-scenario
uv run --no-project python galtl/engines/lcse/lcse.py "大催眠/original" \
    -o "大催眠/_unpacked" --config galtl/engines/lcse/config_daisaimin.json
```

参数：

```
lcse.py [剧本目录] [-o 输出目录] [-t 标题] [--config 配置.json]
```

- 剧本目录默认 `./original`，输出默认 `./_unpacked`；
- `--config` 可选，只用来给系统脚本加注释（`notes`）；不给也能跑。

## 产物

```
_unpacked/
├─ _scenario.md    汇总：文件索引 + 选项一览 + 每文件正文
├─ _strings.tsv    offset / kind（message|choice|resource）/ speaker / text
└─ <原名>.txt      单文件明细：每条字符串的类型与文本 + 选项分组
```

`_scenario.md` 的正文里，消息按指令流顺序排列，说话人合并成「名字：正文」；
选项以 `**【选择肢】　<前缀>**` 块插在对应位置。

## 注意

- `NECEMEM.SNX` 头校验不通过（`8 + 578*12 + 47 != 783`），像另一种/压缩过的
  SNX，工具会跳过并打印原因；其余 303 个全部通过。
- 消息前的 push 里混有语音文件名（`josib_0006`、`ayako_0044`）和正文，工具
  只把**非 ASCII** 的那条当正文，语音文件名归为资源。
- 选项的**跳转目标**没有完整还原：`_TITLE` 的 `0a/08/15`、`_ROOT` 选项后跟的
  场景调用链都在代码区，但语义未全解；工具只保证「选项文本 + 菜单分组」。
- 本工具只做提取，不做回封。回封可参考 `E:\Software\galgame\arc_conv-master\text_conv\lcse.c`
  的 `lcse_get / lcse_put`（会处理文本偏移重定位）。
- 参考资料：`E:\Software\galgame\FuckGalEngine\LC-ScriptEngine\` 的
  `lcse-text-export.cpp` / `lcse-unpack.cpp`。
