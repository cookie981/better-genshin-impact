# PaddleOCR V5 中文

PP-OCRv5 检测模型加中文识别模型。识别中文为主，同时能识别英文和日文，适合想与内置 PP-OCRv6 对比效果，或在部分场景下 V6 识别不理想时使用。

## 使用

1. 在插件页安装并启用本插件；
2. 在本页的“功能 › OCR 模型”中选择“PP-OCRv5 中文”，或者到“设置 › OCR 配置 › OCR 模型”中选择。

切换后立即生效，不需要重启。停用插件后自动回到内置的 PP-OCRv6。

## 说明

- 模型来自 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)（Apache-2.0），与主程序资源包 `BetterGI.Assets.Model` 中的文件相同；
- 只替换文字识别，不影响其他识别功能；
- 硬件加速设置中的 OCR CPU 线程策略同样适用于本插件的模型。
