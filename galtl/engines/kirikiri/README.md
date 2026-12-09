# kirikiri — KiriKiri2 加密 `.ks` / `.tjs`

## 用在哪

| 游戏 | 输入 | 说明 |
|---|---|---|
| 催眠日記 | `original/`（115 个：81 `.ks` + 34 `.tjs`） | `data.xp3` 的 index 被改坏 + RSA-PSS 签名，通用解包器读不了，只能在字节层面静态解密 |

其他 KiriKiri 作品（如 操心術＋）的 `.ks` 是 CP932 明文，**不需要**这里的工具。

## 加密方式

```
文件结构:  [3 字节头: X, X, ~X] + 正文密文
正文还原:  plain[i] = SBOX[ cipher[i] ] ^ key
```

- `SBOX`：256 字节置换表，同一作品的所有文件共用 → 存在该作的 key json（如 `key_saiminnikki.json`）
- `key`：每个文件 1 个字节的常量

`key` 的求法：

- 脚本都以 UTF-16LE BOM 开头，正文前两字节应解出 `FF FE`（SBOX 个别错项会得到 `FF FD`），
  所以可直接反推 `key = SBOX[正文首字节] ^ 0xFF`。本作 115 个文件全部适用，且与字节分布猜测一致。
- 没有 BOM 时才退回猜：`.ks` 用 `ref_hist` 的整文件字节分布相似度，`.tjs` 用 UTF-16 代码文本打分。

`SBOX` 的来历：不是周期 XOR，也不是 UTF-16 双字节 XOR——试过都失败。先用 KrkrDump 在运行时
dump 出 45 个明文 `.ks` 样本，逐字节配对建映射；发现各文件的映射表之间**整体只差一个常量 XOR**
（`表_file[k] = SBOX[k] ^ key_file`），于是把 45 组按各自 key 对齐后投票补全 SBOX。
45 个有运行时明文的文件，静态解密结果与 dump **逐字节 100% 一致**。

## 工具

| 文件 | 作用 |
|---|---|
| `decrypt_ks.py` | 解密：递归 `.ks` / `.tjs`、保持相对路径；优先用 BOM 定 key，无 BOM 时 `.ks` 用 `ref_hist`、`.tjs` 用代码文本打分；`--build` 可用新的明密文对重推 SBOX |
| `convert_ks.py` | 解密后的 UTF-16LE `.ks` → 「说话人：台词」纯文本；`--utf8` 可另存一份 UTF-8 副本 |
| `key_<slug>.json` | 密钥表：256 字节 SBOX + `ref_hist`（无 BOM 时猜 `.ks` 的 key） |

密钥表按作品命名、集中放在本目录（一部作品一份），解密时用 `--key` 指定用哪份。现有的：

| 作品 | key json |
|---|---|
| 催眠日記 | `galtl/engines/kirikiri/key_saiminnikki.json` |

纯标准库，系统 Python 即可。

## 用法

```bash
cd A:/Galgame/_unpack-scenario

# 1) 解密（original 整棵树 -> _plain，保持子目录）
python galtl/engines/kirikiri/decrypt_ks.py 催眠日記/original 催眠日記/_plain \
    --key galtl/engines/kirikiri/key_saiminnikki.json

# 2) 抽纯对话（只处理 scenario/ 下的 61 个对话脚本；需要 UTF-8 副本时加 --utf8 <目录>）
python galtl/engines/kirikiri/convert_ks.py 催眠日記/_plain/scenario 催眠日記/script_text

# 新游戏 / 有新明密文对时，重推一份本作专用的 key json，仍放本目录
python galtl/engines/kirikiri/decrypt_ks.py --build <密文目录> <明文目录> -o galtl/engines/kirikiri/key_<slug>.json
```

`--key` 必填；不传会直接报错提示。

## 为什么 key json 按游戏分

- `SBOX` 是「密文字节 → 明文字节」的置换表，取决于引擎版本 / 保护壳实现，**不能假定各作通用**；
- `ref_hist` 是该作 `.ks` 明文的字节分布（UTF-16 日文下的 `00`/`30`/`2a`/`0d`/`0a`/`5b`/`5d`…），
  只给**没有 BOM** 的 `.ks` 兜底挑 key。换一部作品、语种或编码，分布就变了，硬套会挑错 key。

所以文件名带作品名（`key_saiminnikki.json`），和代码一起放在 `galtl/engines/kirikiri/`——
像一份「按作登记的密钥库」，新增作品就多一个 `key_<slug>.json`，靠 `--key` 选，不会互相覆盖。
真确认两作用同一套 SBOX 时，也可以共用同一个 json，但 `ref_hist` 仍建议各自重算。

## 对 KrkrDump 的依赖（一次性，已固化）

**为什么要它**：静态解密要同时求出两个未知量——256 字节置换表 `SBOX` 和每文件 1 字节的 `key`。
这两样都没法只从密文本身推出来，必须拿「同一文件的**密文** + **运行时明文**」成对样本做逐字节映射。
催眠日記的 `data.xp3` index 被改坏且带 RSA-PSS 签名，GARbro 这类通用 xp3 解包器读不了；
KrkrDump 让游戏自己解密、再把结果落盘，正好绕过 index，补上「明文」这一半。
没有这批样本，就没有 `key_saiminnikki.json` 里的 `SBOX` 和 `ref_hist`。

**催眠日記当时的实际过程**：密文那半是事先从 `data.xp3` 拆出的 61 个 `.ks`，KrkrDump 只负责
产出明文那半。启动一次 `saimin.exe`，dump 到 **45 个**被引擎读到的 `.ks`；与密文按同名配对后，
逐字节建映射 → 发现各文件的映射只差一个常量 XOR → 45 组按各自 key 对齐投票补全 `SBOX` →
剩下 16 个（`natsuki_072` + 15 个 `omake_*`）没有运行时明文，用 256 个候选 key 逐个解密、
按整文件字节分布挑。所以**不需要把剧情跑一遍**：文件只要被引擎读到就能拿到，没读到的也能靠
key 穷举补上。

后来补抽到 115 个（新增 34 个 `.tjs` 和 20 个 system `.ks`，完整集在 `original/`）。这些文件
同样以 BOM 开头，key 可直接反推；解密结果验证为同一套 `SBOX`，不需要重新取样。

**现在还要吗**：日常解密**不需要**。`decrypt_ks.py` 只读 key json；只有在「新作要逆向」或
「要重推/修正 SBOX」时才要重新取样。

**它是什么**：KiriKiri 的运行时解包/内存 dump 工具，不是调试器也不是 IDA 那种逆向框架。
`KrkrDumpLoader.exe` 以挂起方式启动游戏 exe，把 `KrkrDump.dll` 注入进程；dll 钩住引擎的
`V2Link`/文件流，游戏正常读取 `.xp3` 内容时把**已解密**的字节写到 `outputDirectory`。
所以它不破加密算法，只是搭游戏解密的便车——这也意味着**游戏没读到的文件不会出现**
（未进入的分支、没播到的脚本都拿不到），取样时要让引擎实际读到目标文件。

**来源**：<https://github.com/crskycode/KrkrDump>（v1.5；催眠日記取样时用的是 v1.4）。
解压目录目前只有 loader 和 dll，**缺 `KrkrDump.json`**，用前要自己建（`outputDirectory`
指向该目录下的 `out` 即可）；dll 是 32 位（PE machine `0x014c`），只能注入 32 位游戏进程，
64 位 krkrz 作品要换 64 位版本。

**用法**：

1. `KrkrDumpLoader.exe`、`KrkrDump.dll`、`KrkrDump.json` 放同一目录（json 与 dll 同基名）。
2. 写 `KrkrDump.json`（输出目录用绝对路径，最好是新的空目录）：

   ```json
   {
     "logLevel": 1,
     "enableExtract": true,
     "outputDirectory": "E:\\Software\\galgame\\KrkrDump v1.5\\out",
     "rules": [],
     "includeExtensions": [".ks", ".tjs", ".txt"],
     "excludeExtensions": [],
     "decryptSimpleCrypt": false
   }
   ```

   `rules` 是正则过滤，`includeExtensions`/`excludeExtensions` 二选一；只要脚本就只留 `.ks`。
   `decryptSimpleCrypt` 只对 krkrz 的 SimpleCrypt 文本有用，催眠日記是自定义 SBOX，**保持 false**，
   靠引擎自己解密后 dump 即可，开了反而可能把已是明文的输出再动一遍。
3. 运行 `KrkrDumpLoader.exe <游戏 exe 的绝对路径>`（或把游戏 exe 拖到 loader 上），
   游戏会正常启动，控制台按 `logLevel` 打日志。
4. 让游戏读到要取的文件（进标题、读档、进场景都算），dll 把读到的内容持续写到
   `outputDirectory`，`.ks` 为解密后的 UTF-16LE 原始字节。取够了退出游戏。
5. 把 dump 目录与密文目录按同名文件配对，用 `decrypt_ks.py --build` 反推 key json（见上文）。

**注意**：注入型工具容易被杀软拦；不要拿它当通用 xp3 解包器（它只 dump 实际读取的文件，
也不会还原目录结构以外的 index）；取样产物只用于建表，不要混进游戏目录。

## 产物格式

```
【憂いを帯びたお嬢様】        场景标题（来自 *main_011|xxx）
亮太郎：さて、と……           有说话人的台词
俺はニヤニヤしながら…         没有说话人的旁白
【选项】                     选择点
  1. なつきの顔にぶちまける
【分支：なつきの顔にぶちまける】 选项对应的分支入口
```

说话人取自 `[名前 id=【…】]`，遇到 `[￥]` 换行后清空，所以旁白不会挂上说话人；
选项来自 `*eja_a|文本` 这类带 `|` 的标签（与文件同名的那个是场景标题，不算选项）。

## 注意

- `original/` 是完整密文（115 个，**不要删**）；`_plain/` 是解出的 UTF-16LE 明文，可随时重建。
- KrkrDump 只用于当初取样，产物已固化在日常流程之外，正常提取不需要它（原因与用法见上文
  「对 KrkrDump 的依赖」）。

---

## 漢化流程（`engine.py`、`xp3.py`、`ks.py`）

适用：**未加密的标准 XP3 + 明文 KAG `.ks`**（CP932 / UTF-8 / UTF-16LE 均可）。加密作品先用上面的
`decrypt_ks.py` 或外部工具解出明文，这一层不处理加密（加密条目会被跳过）。

| 文件 | 作用 |
|---|---|
| `xp3.py` | XP3 读写：v1/v2 头、zlib 索引与数据段、多段文件、adler32 校验、未知 chunk 原样保留；未修改文件搬运原始段字节，「解包不改再封包」逐字节一致。也可当 CLI：`python -m galtl.engines.kirikiri.xp3 list/unpack/pack/repack` |
| `ks.py` | `.ks` 逐行抽取可翻译本文（对白、`*label|标题`），跳过注释、`@` 指令、`[iscript]` 块；回写只替换本文，行首/行尾 tag 与换行原样保留，改过的文件以 UTF-16LE+BOM 写出 |
| `engine.py` | `KiriKiriEngine`：`unpack` 只解 `.ks` 到 `work/orig/`；条目 id = `包内路径#文件内序号`（从 0 起；旧版 `#行号` 用 `legacy_ids()` 一次性对照，行号留在 `meta.line`），patch 里平放的同名脚本视为覆盖原路径；`inject` 写 `work/patch/`；`repack` 打成 `out_dir/patch.xp3`（相对游戏根目录，游戏已有则 `patchN.xp3`）；`verify` 检查每个封包原样重封与原档一致、每个脚本解码再编码与原档一致 |

| `tlg.py` | TLG5 / TLG6（3/4 色、含 TLG0 sds 外壳）纯 Python 解码成 PNG，按 GARbro `ImageTLG.cs` 移植；720p 一张约 6 秒，结果缓存在 `work/res/` |

### 预览数据（`Entry.meta`）与说话人

`extract` 逐行追踪 KAG 状态，每句填 `voice`（只属于下一句）、`bg`、`sprites`（由后往前）、`textbox`（`[position]` 的 `frame` 与框），
`Entry.speaker` 取自说话人样式。规则在 `ks.DEFAULT_RULES`，各作宏不同时用 `options["kag"]` 覆盖任一键，例如：

```json
{"kag": {"voice": {"vo": "file"}, "sprite": {"chara_show": "storage"}, "sprite_slot": ["name"],
         "speaker": ["^\\[say who=(?P<name>[^\\]]+)\\]"]}}
```

默认涵盖：语音 `voice/playvoice/vo/playse`；背景 `bg/back` 与 `image layer=base`；立绘 `fg/chara/char/ld/stand` 与 `image layer=数字`，
`clfg/cl/freeimage/chara_hide/fgout` 清除；说话人 `[名前 id=【X】]`、`[ns]X[nse]`、`[name text=X]`、独立一行的 `【X】` 或 `#X`，
遇到 `[p]/[pg]/[cm]/[er]/[￥]/[改ページ]` 清空。`[macro]…[endmacro]` 与 `[iscript]` 块整段跳过。注意：说话人规则也决定本文从哪里开始，
回写时用同一份规则，**改了 `kag` 选项要重新抽取**。

`resource(work_dir, name)` 按需从原封包取文件（不分大小写、可省扩展名，按 png/jpg/bmp/tlg/ogg/wav 顺序找），后面的 patch 封包覆盖前面的。

译文里的换行会转成 `[r]`；行中间的 tag（`[r]`、`[ruby …]` 等）译者必须原样保留。

### 中文显示方案（调查结论，**未经真实游戏验证**）

1. **脚本编码**：吉里吉里2 读到 UTF-16LE BOM 就按 Unicode 解（催眠日記的脚本本身就是 UTF-16LE+BOM，已证明可行）；
   无 BOM 时按系统 ANSI 码页（日文系统 CP932）。所以译文脚本一律写 UTF-16LE+BOM，在中文系统上也不会乱码。
   吉里吉里Z 同样认 BOM。
2. **没翻译的 CP932 脚本**在非日文系统上仍会乱码，需要转区工具（Locale Emulator）或把全部 `.ks` 都转成 UTF-16
   放进 patch（后续可加选项，尚未实现）。
3. **字体**：KAG 的字体在 `Config.tjs`（`defaultFace` / `userFace` 等）和脚本 `[deffont face=…]` / `[font face=…]`
   指定，原作多为 MS ゴシック/明朝，缺简繁汉字时会显示方块或落到系统替代字体。做法：patch 里放改过 face 的
   `Config.tjs`（或在首个脚本加 `[deffont face="微软雅黑"]`），必要时随补丁附字体并说明安装。
4. **预渲染字体**：若游戏用 `mapPrerenderedFont` 加载 `.tft`，只含原作用到的日文字形，必须用吉里吉里附带的
   字体生成工具按译文字符集重新生成，否则中文全缺字。
5. **patch.xp3 的放法**：目前文件平放在 patch 根目录（吉里吉里按文件名在 autopath 中查找），同名冲突时报错；
   是否所有作品都会优先读 patch 根目录，需拿真实游戏确认。

### 尚未经真实游戏验证的部分

- 所有测试都是合成 XP3（`tests/test_kirikiri.py`）；真实封包的 v2 垫子头、`time`/krkrz 额外 chunk、多段文件只按格式文档实现。
- patch.xp3 平放 / `patchN.xp3` 命名能否被各作读到。
- 抽取规则对各作自订宏（说话人标签、选项宏如 `[link]`/`@seladd text=`）的覆盖程度；目前不识别说话人。
- 上面的中文字体方案。
- 预览：默认标签表只是常见写法，各作要按实际宏调 `options["kag"]`；`playse` 也当语音（可能把音效当语音）；
  不处理 `page=back` + `trans` 的时序、立绘的坐标/表情差分合成、`sgat` 差分 TLG。
- TLG 解码只与测试内的编码器互相验证（含 32 种滤波、逸出码），尚未用官方编码器产出的真实 TLG 核对；不支持 TLG6 灰阶。


## 加密封包与加密文字（2026-12 以催眠日記实测）

**结论：催眠日記不需要 SBOX，也不需要 KrkrDump。** 上面「加密方式」一节的 SBOX 其实是两层标准机制叠在一起：

1. **XP3 解密滤镜**（`saimin.tpm` 提供）：索引本身是标准 XP3 v2，只是每个条目都带加密旗标（`0x80000000`），
   另有一个「$$$ This is a protected archive $$$」占位条目和数据区开头的防解包警示 PNG，通用解包器因此报错。
   滤镜是每文件 1 字节 XOR，金钥由明文 adler32 推出：本编 `(adler >> 3) & 0xff`，特典CD `~(x ^ ((adler & 0xff) + 1))`。
   `xp3.py` 把这类公式参数化（`shift/add/inv`），**用 adler32 自动验证、自动侦测**，不必写死；静态反汇编 tpm 的滤镜函数可确认。
2. **吉里吉里标准文字加密 mode 1**：文件头 `FE FE 01 FF FE`，之后每个 UTF-16 单位奇偶位元互换。
   旧 SBOX 逐项等于「位元互换 ^ 0xE5」（256/256 项吻合），所谓「个别错项把 FE 解成 FD」是因为 BOM 本身没被互换。
   `ks.py` 直接支持 mode 0/1（mode 2 压缩尚未支持），写回时输出普通 UTF-16LE+BOM，引擎两种都能读。

**`decrypt_ks.py` / `key_saiminnikki.json` 已被上述新做法取代**，文件保留作历史记录，新流程（`engine.py`）不再使用。本作巨集对应（语音在 `[名前 file=]`、
背景 `背景`/`イベント`、立绘经 `DefineStand.tjs` 的字典转档名）放在 `config_saiminnikki.json`，GUI 可直接选用；
立绘字典用 `kag.sprite_tables` 从解出的 `.tjs` 读取（只认字面值，不执行 TJS）。

`repack` 会整块搬运原包数据区（段可能共用、重叠、乱序，还有警示图），所以原样重封逐字节一致；
原包有滤镜时 `patch.xp3` 也用同一滤镜加密。

### 催眠日記的发布方式与中文显示（方案 A，待使用者实测）

- **只附 `patch.xp3`**（游戏已有则 `patchN.xp3`），放游戏根目录；不改原封包、exe、tpm、`.sig`。
  游戏自己的 `system/Boot.tjs` 在 data/events/voice 之后挂载 `patch.xp3`、`patch2.xp3`…（以根目录为 autopath），
  所以 patch 里平放的同名脚本会盖掉原档。patch 条目用与原包相同的 tpm 滤镜加密。
  `.sig` 只给「ファイル破損チェックツール」用（公钥在其 ini），exe 与脚本里都找不到对 `.sig` 的检查。
- **脚本编码**：译文脚本写成 UTF-16LE+BOM，引擎直接按 Unicode 读，中文不需转码。
- **字型指定处**（静态读码所得）：
  - 对话框：`system/KAGConfig.tjs` 的 `userFace`（`MessageLayer.tjs` 的 `defaultFace="user"` 会用它），原作是日文黑体。
  - 存读档画面：`system/gamesystem/SysLoad.ks`、`SysSave.ks` 里的 `[font face=…]`。
  - 玩家在游戏内改过字体时会记在系统存档（`scflags.chDefaultFace`），会盖过 `userFace`；实测时用全新的存档目录。
  - 本作没有用预渲染字体（找不到 `mappfont`/`.tft`），所以不需要重做字形。
- **建议做法**：先只放译文脚本实测；若缺字（方块）或字形难看，在专案选项设 `font_name`（如「Microsoft JhengHei」或「微軟正黑體」）。
  repack 会自动把所有 `.tjs` 的 `userFace = "…"` 和 `.ks` 的 `[font/deffont face=…]`、`@font face=…` 换成该字体并放进 patch
  （纯文字替换，只认字面值，不执行 TJS；有译文的脚本以译文版本为底）。`.tjs` 里找不到 `userFace` 字面设定时 verify 会回报。
  没有任何译文时也能只出字体 patch，方便先测字体。