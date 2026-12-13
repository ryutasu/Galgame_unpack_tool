# kirikiri — KiriKiri2 / KiriKiriZ（KAG）

GUI 引擎 `kirikiri`：XP3 解包（含 tpm 每档 XOR 滤镜自动侦测）、`.ks` 文字加密 mode 0/1/2、
KAG 抽取与回写、TLG 预览，成品为 `patch.xp3`。旧的 `decrypt_ks.py` / `convert_ks.py` / `key_saiminnikki.json`
（SBOX 静态解密）已被下文「加密封包与加密文字」的做法取代并删除，需要时可从 git 历史取回。

## 漢化流程（`engine.py`、`xp3.py`、`ks.py`）

适用：标准 XP3（未加密，或 tpm 为可由 adler32 侦测的每档 XOR 滤镜）+ KAG `.ks`（CP932 / UTF-8 / UTF-16LE /
吉里吉里文字加密 mode 0/1/2）。加密脚本的滤镜不在已知公式内时，`unpack` 直接报错，需先分析该作的 `.tpm`。

| 文件 | 作用 |
|---|---|
| `xp3.py` | XP3 读写：v1/v2 头、zlib 索引与数据段、多段文件、adler32 校验、未知 chunk 原样保留；未修改文件搬运原始段字节，「解包不改再封包」逐字节一致。也可当 CLI：`python -m galtl.engines.kirikiri.xp3 list/unpack/pack/repack` |
| `ks.py` | `.ks` 逐行抽取可翻译本文（对白、`*label|标题`），跳过注释、`@` 指令、`[iscript]` 块；回写只替换本文，行首/行尾 tag 与换行原样保留，改过的文件以 UTF-16LE+BOM 写出 |
| `engine.py` | `KiriKiriEngine`：`unpack` 只解 `.ks` 到 `work/orig/`；条目 id = `包内路径#文件内序号`（从 0 起；旧版 `#行号` 用 `legacy_ids()` 一次性对照，行号留在 `meta.line`），patch 里平放的同名脚本视为覆盖原路径；`inject` 写 `work/patch/`；`repack` 打成 `out_dir/patch.xp3`（解包时游戏已有 patch 则 `patchN.xp3`），内含 `galtl_patch` 标记条目，游戏资料夹里已有本工具的补丁时，重新解包会略过它（不把译文当原文；`allow_patched` 时照解，供合并译文收回），重打包沿用同一名称；`inject` 时译文的 `[标签]` 与原文不同（`[r]` 除外）会报错并给出条目位置，字面 `[` 要写成 `[[`；`verify` 检查原封包解包后未被改动、每个脚本解码再编码与原档一致 |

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

**结论：催眠日記不需要 SBOX，也不需要 KrkrDump。** 旧做法的 SBOX 其实是两层标准机制叠在一起：

1. **XP3 解密滤镜**（`saimin.tpm` 提供）：索引本身是标准 XP3 v2，只是每个条目都带加密旗标（`0x80000000`），
   另有一个「$$$ This is a protected archive $$$」占位条目和数据区开头的防解包警示 PNG，通用解包器因此报错。
   滤镜是每文件 1 字节 XOR，金钥由明文 adler32 推出：本编 `(adler >> 3) & 0xff`，特典CD `~(x ^ ((adler & 0xff) + 1))`。
   `xp3.py` 把这类公式参数化（`shift/add/inv`），**用 adler32 自动验证、自动侦测**，不必写死；静态反汇编 tpm 的滤镜函数可确认。
2. **吉里吉里标准文字加密 mode 1**：文件头 `FE FE 01 FF FE`，之后每个 UTF-16 单位奇偶位元互换。
   旧 SBOX 逐项等于「位元互换 ^ 0xE5」（256/256 项吻合），所谓「个别错项把 FE 解成 FD」是因为 BOM 本身没被互换。
   `ks.py` 直接支持 mode 0/1/2（2 为 zlib 压缩），写回时输出普通 UTF-16LE+BOM，引擎两种都能读。

本作巨集对应（语音在 `[名前 file=]`、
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
### 免转区（`options.locale_free`，不靠 Locale Emulator；静态分析结论，待实机确认）

用 Windows 版「输出完整游戏」选免转区时，若成品不是以 `locale_free` 打包，工具会询问后自动开启并重新打包，不必手动设定。

催眠日記的 exe（KiriKiri2，2008）静态导入的多是 ANSI API，但在 NT 系统上会用 `GetProcAddress` 动态取
`GetGlyphOutlineW`、`TextOutW`、`GetTextExtentPoint32W`、`CreateFileW`、`FindFirstFileW`、`GetFileAttributesW`，
所以**文字绘制与封包读取走 Unicode**，中文字形不受系统语系影响。仍依系统语系（ANSI）转码的地方：

| 位置 | 本作现况 | 靠资料能否解决 |
|---|---|---|
| 无 BOM 的文字档（`.ks`/`.tjs` 等） | 全部是 mode 1 加密的 UTF-16，没有 CP932 脚本（只有防解包占位 `.txt`） | 能：`locale_free` 把 CP932 文字档转成 UTF-16LE+BOM 放进 patch |
| 字型名（`CreateFontIndirectA`） | `userFace` 是日文字型名，简繁系统多半没有 | 能：`locale_free` 预设改成英文名 `Microsoft JhengHei`／`Microsoft YaHei`（Windows 10 起各语系内建），或用 `font_name` 指定；字型名请用 ASCII |
| 视窗标题、选单、`System.inform` 对话框（`SetWindowTextA`、`InsertMenuItemA`、`MessageBoxA`） | 日文字串，在简中、繁中、日文三种码页都编得出 | 部分：只靠资料时译文要选三种码页（936/950/932）都有的字，否则显示 `?`；用免转区元件（`compat/`，`remember_w2a`）可完整显示 |
| 存档路径（`CreateDirectoryA`；`我的文件\<maker>\<标题>`） | 作品名的汉字三种码页都有 | 能：不要翻译 `APP_TITLE`／存档资料夹名 |
| 安装路径（`GetModuleFileNameA`） | 游戏目录名含系统码页没有的字时会读不到封包 | 不能：请放纯 ASCII 路径，或用免转区元件（回传 8.3 短档名） |
| plugin（`extrans.dll`、`wuvorbis.dll`） | 二进位，与语系无关 | 不需处理 |

## 操心術+（2006，KiriKiri2；2026-12 静态分析）

- 只有单一 `data.xp3`（v1 头）。条目都标了加密旗标，但内容是明文：自动侦测为固定 XOR `{'const': 0}`（`xp3.py` 的候选含整包固定 1 字节 XOR）。没有 `.tpm`。
- `.ks`/`.tjs` 是 CP932 明文（无 BOM），译文照常写成 UTF-16LE+BOM。免转区时用 `locale_free`。
- `system/Initialize.tjs` 会挂载 `patch.xp3` 与 `patch2.xp3`…，所以 patch 方式适用。`data.xp3.sig` 为 ECC/MD5 签名档，exe 内找不到对 `.xp3` 签名的检查（待实机确认）。
- 巨集对应在 `config_soushinjutsu_plus.json`：说话人 `[charnmtag item=]`（只对下一个 `[pr]` 有效）、语音 `[setag cmd=voice item=]`、背景 `[bgtag item=]`/`[effecttag item2=]`、立绘 `[char1tag item=]`/`[char2tag item1= item2=]`（值即图档名，`off` 为清除）、选项 `[menutag item1~3=]` 的属性文字。
  `mctag`/`drugtag`/`flagtag`/`effecttag` 的日文属性是脚本比对用的关键字，不能翻，所以不抽。

通用规则（`ks.DEFAULT_RULES`，默认值不影响旧作）：`text_attrs`（属性文字抽成 kind="choice"，回写一律加双引号、不可含 `"` `]`）、
`sprite_replace`、`off_values`、规则值 `{"attr", "when"}`、sprite 多属性；值以 `&` 开头（TJS 式）不当资源名。
另修正：标签内引号里的 `]` 不再被当成标签结尾；以 `[` 开头的未闭合标签行不当本文。前者让催眠日記系统脚本少了 318 条程式码碎片（剧本条目不变）。
