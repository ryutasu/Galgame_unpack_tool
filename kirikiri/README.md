# kirikiri — KiriKiri2 加密 `.ks`

## 用在哪

| 游戏 | 输入 | 说明 |
|---|---|---|
| 催眠日記 | `_encrypted_orig/*.ks`（61 个） | `data.xp3` 的 index 被改坏 + RSA-PSS 签名，通用解包器读不了，只能在字节层面静态解密 |

其他 KiriKiri 作品（如 操心術＋）的 `.ks` 是 CP932 明文，**不需要**这里的工具。

## 加密方式

```
文件结构:  [3 字节头: X, X, ~X] + 正文密文
正文还原:  plain[i] = SBOX[ cipher[i] ] ^ key
```

- `SBOX`：256 字节置换表，同一作品的所有文件共用 → 存在该作的 key json（如 `key_saiminnikki.json`）
- `key`：每个文件 1 个字节的常量

不是周期 XOR，也不是 UTF-16 双字节 XOR——试过都失败。能推出来靠的是：
先用 KrkrDump 在运行时 dump 出 45 个明文样本，逐字节配对建映射；
发现各文件的映射表之间**整体只差一个常量 XOR**（`表_file[k] = SBOX[k] ^ key_file`），
于是把 45 组按各自 key 对齐后投票补全 SBOX；
未知文件的 key 只有 256 种可能，用**整文件字节分布相似度**挑（正确解 0.83~0.95，错解 0.6 以下）。

45 个有运行时明文的文件，静态解密结果与 dump **逐字节 100% 一致**。

## 工具

| 文件 | 作用 |
|---|---|
| `decrypt_ks.py` | 解密：自动猜每文件的 key；`--build` 可用新的明密文对重推 SBOX |
| `convert_ks.py` | 解密后的 UTF-16LE `.ks` → UTF-8，同时抽「说话人：台词」纯文本 |
| `key_<slug>.json` | 密钥表：256 字节 SBOX + `ref_hist`（明文典型字节分布，用来猜 key） |

密钥表按作品命名、集中放在本目录（一部作品一份），解密时用 `--key` 指定用哪份。现有的：

| 作品 | key json |
|---|---|
| 催眠日記 | `tool/kirikiri/key_saiminnikki.json` |

纯标准库，系统 Python 即可。

## 用法

```bash
cd A:/Galgame/_unpack-scenario

# 1) 解密（密文目录 -> UTF-16 明文目录）
python tool/kirikiri/decrypt_ks.py 催眠日記/_encrypted_orig 催眠日記/_plain \
    --key tool/kirikiri/key_saiminnikki.json

# 2) 转 UTF-8 + 抽纯对话
python tool/kirikiri/convert_ks.py 催眠日記/_plain 催眠日記/scenario 催眠日記/script_text

# 新游戏 / 有新明密文对时，重推一份本作专用的 key json，仍放本目录
python tool/kirikiri/decrypt_ks.py --build <密文目录> <明文目录> -o tool/kirikiri/key_<slug>.json
```

`--key` 必填；不传会直接报错提示。

## 为什么 key json 按游戏分

- `SBOX` 是「密文字节 → 明文字节」的置换表，取决于引擎版本 / 保护壳实现，**不能假定各作通用**；
- `ref_hist` 是该作明文的字节分布（UTF-16 日文下的 `00`/`30`/`2a`/`0d`/`0a`/`5b`/`5d`…），
  拿来给未知文件挑 key。换一部作品、语种或编码，分布就变了，硬套会挑错 key。

所以文件名带作品名（`key_saiminnikki.json`），和代码一起放在 `tool/kirikiri/`——
像一份「按作登记的密钥库」，新增作品就多一个 `key_<slug>.json`，靠 `--key` 选，不会互相覆盖。
真确认两作用同一套 SBOX 时，也可以共用同一个 json，但 `ref_hist` 仍建议各自重算。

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

- 游戏目录里的 `_encrypted_orig/` 是原始密文，**不要删**：`key_saiminnikki.json` 的 SBOX 与 key 推测都依赖它，重推时要重新配对。
- KrkrDump 只用于当初取样，产物已固化在日常流程之外，正常提取不需要它。
