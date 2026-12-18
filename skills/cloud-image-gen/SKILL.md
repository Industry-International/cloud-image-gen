---
name: cloud-image-gen
description: 使用本机 IM 工具调用已配置的云端生图 API。用于用户要求用 IM、自己的 API Key、第三方中转接口、Gemini 或 OpenRouter 文生图，并将图片保存到本地时。
---

# IM 云端生图

优先调用 MCP 服务 `im-cloud` 的 `image_status`，只读取本机配置。若 `configured` 为 false，请用户双击 `E:\MOD\IM\start.pyw`，在「服务设置」里填写地址和密钥，点「获取模型」选择后保存。密钥只在本地窗口输入。

1. 按用户的描述整理 `prompt`，保留原文、风格、构图及画面必须出现的文字。只提交与图片有关的内容。
2. 调用 `generate_image`，参数示例：`{"prompt":"月光下的蓝色小船，水彩插画"}`。未指定尺寸时省略 `size`。指定时参考状态中的 `size_examples`：OpenAI Images 使用像素尺寸，Gemini 和 OpenRouter 使用宽高比。
3. 生成会使用云端额度。按用户要求的张数调用，每次一张。超时或报错后先报告，避免重复扣费。成功时读取 `path`、`width`、`height`，在支持的客户端展示图片并附本地路径。

未接入 MCP 时使用 PowerShell，命令在任意目录均可执行，读取标准输出的 UTF-8 JSON：

```powershell
& 'E:\MOD\IM\.venv\Scripts\python.exe' 'E:\MOD\IM\im.py' status
& 'E:\MOD\IM\.venv\Scripts\python.exe' 'E:\MOD\IM\im.py' generate --prompt '月光下的蓝色小船，水彩插画'
```

命令行只在 `configured` 为 true 后执行生成。将提示词作为单个参数传入；PowerShell 单引号字符串内部的单引号写成两个单引号。退出码非零时读取 `error`。
