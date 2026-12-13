# 第三方聲明

YumeTrans 用到或參考了下列他人的作品。各自的授權條款不因本專案的授權而改變。

## 程式碼中移植或參考的部分

### GARbro（MIT）

下列檔案的演算法移植自或參考 [morkt/GARbro](https://github.com/morkt/GARbro)：

- `galtl/engines/qlie/pack.py`（ArcQLIE.cs、Encryption.cs、QlieMersenneTwister.cs）
- `galtl/engines/kirikiri/tlg.py`（ImageTLG.cs，原始解碼器作者 W.Dee）
- `galtl/engines/topcat/tcd.py`（ArcTCD3.cs）
- `galtl/engines/lcse/lst.py`（ArcLST.cs）
- `galtl/engines/yuris/ypf.py`（ArcYPF.cs，僅對照格式常數）

```
The MIT License (MIT)

Copyright (c) 2014-2020 morkt

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 隨 Windows 發行包一起散布的元件

| 元件 | 授權 | 來源 |
| --- | --- | --- |
| PySide6／Qt | LGPL-3.0 | https://www.qt.io/ （以獨立 DLL 形式附上，可自行替換） |
| OpenCC | Apache-2.0 | https://github.com/BYVoid/OpenCC |
| cryptography | Apache-2.0 或 BSD-3-Clause | https://github.com/pyca/cryptography |
| fontTools | MIT | https://github.com/fonttools/fonttools |
| Python | PSF-2.0 | https://www.python.org/ |
| 內附字型：GalTL Rounded（改自 Resource Han Rounded）、Noto Sans CJK、小賴字體、悠哉字體、霞鶩文楷 | SIL OFL 1.1 | 授權全文在發行包的 `galtl/tools/fonts/OFL*.txt`，輸出遊戲時也會一併附上 |

## 不隨本工具散布、由使用者同意後自行下載的項目

| 項目 | 授權 | 來源 |
| --- | --- | --- |
| llama.cpp（llama-server） | MIT，Copyright (c) 2023-2026 The ggml authors | https://github.com/ggml-org/llama.cpp |
| Sakura-7B-Qwen2.5-v1.0-GGUF（翻譯模型） | CC BY-NC-SA 4.0 | https://huggingface.co/SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF |

Sakura 模型為非商業授權。把它產生的譯文用於商業用途前，請自行取得模型作者的同意。
