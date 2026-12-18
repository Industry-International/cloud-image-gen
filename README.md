# IM 云端生图

Windows 本地客户端。提示词发给选定的云端模型，图片经校验后存入项目的 `outputs\`。无需本地模型、显卡驱动或常驻 Web 服务。

## 首次使用

1. 在资源管理器双击 [start.pyw](start.pyw) 直接打开窗口，无需 CMD。首次启动需要带 Tk 的 Python 3.12 和网络，会在项目的 `.venv` 中安装依赖。如果系统未关联 `.pyw`，可使用 [start.cmd](start.cmd)，命令行会在启动后退出。
2. 在「服务设置」选择接口，填写基础地址和 API Key，点「获取模型」。在模型 ID 框输入关键词，按 ↓ 或点下拉箭头选中一项，再点「保存并启用」。也可手填模型 ID。每个接口类型保存一套配置。
3. 在「生成图片」填写提示词，点「生成一张」。预览下方可以复制路径或打开文件夹。按服务商规则计费，超时后请先查云端记录。
4. 后续 Agent 可以独立运行，关闭窗口不影响使用。切换服务商后下次请求会读取新配置。

「获取模型」只查询当前地址下的 `GET /models`，不提交生图请求，也不保存设置。原地址已保存密钥时可留空。模型名中含 image、flux 等关键词的候选优先显示。部分兼容接口返回通用模型列表，请以服务商实际支持的生图模型为准。

| 接口 | 基础地址示例 | 自动拼接的路径 | 尺寸 |
| --- | --- | --- | --- |
| OpenAI / 兼容 Images API | https://api.openai.com/v1 | /images/generations | 如 1024x1024、1536x1024 |
| Google Gemini | https://generativelanguage.googleapis.com/v1beta | /models/模型ID:generateContent | 如 1:1、16:9、9:16 |
| OpenRouter · Chat | https://openrouter.ai/api/v1 | /chat/completions | 如 1:1、16:9、9:16 |

第三方兼容接口请按其文档修改基础地址与模型 ID，地址应包含所需版本前缀。选 `auto` 时由模型决定尺寸。OpenAI 兼容接口读取 `data[0].b64_json` 或直连公网 HTTPS 图片 URL；Gemini 读取内嵌图片；OpenRouter 读取 `message.images`。每次请求保存第一张 PNG、JPEG 或 WebP 图片，最大 32 MiB、3200 万像素。

**密钥**：在本机窗口中填写原始密钥，不加 Bearer。Windows DPAPI 加密整个配置，存放在 `%LOCALAPPDATA%\IM-Cloud\profiles.dat`。修改服务地址需要重新输入密钥。只对信任的服务使用对应密钥。读取设置与生成需要使用同一 Windows 账户。MCP 和 CLI 的工具参数中没有密钥、服务地址或输出目录选项。

## 通过 Agent 使用

**Skill**：[skills/cloud-image-gen/SKILL.md](skills/cloud-image-gen/SKILL.md) 包含 MCP 和命令行两种调用方式。可把整个 `cloud-image-gen` 目录放进支持 Agent Skills 的客户端技能目录。当前安装路径为 `E:\MOD\IM`，移动项目后需更新 Skill 内的路径并重新复制 MCP 配置。

在识别到该 Skill 的会话中发送：

```text
用 $cloud-image-gen 生成一张暖色灯光下的书店插画，给我本地图片路径。
```

**MCP**：支持 `mcpServers` 的客户端，在「Agent 接入」复制 JSON，合并到已有配置，重启客户端。其他客户端使用 stdio，命令为项目内的 `.venv\Scripts\python.exe`，两个参数分别为 `im.py` 的绝对路径和 `mcp`。设置客户端工具超时长于生图超时，例如 300 秒。无需在 MCP 配置粘贴 Key。

| 工具 | 入参 | 结果 |
| --- | --- | --- |
| `image_status` | `{}` | 本机是否配置、模型、默认尺寸、可用尺寸示例、输出目录 |
| `generate_image` | `{"prompt":"清晨薄雾中的小木屋"}`，可选 `size` | `path` 绝对路径、宽高、格式、服务商、模型 |

**PowerShell / CLI**：

```powershell
Set-Location E:\MOD\IM
.\.venv\Scripts\python.exe im.py status
.\.venv\Scripts\python.exe im.py mcp-config
.\.venv\Scripts\python.exe im.py generate --prompt '雨夜街角的咖啡馆，温暖的橙色灯光'
```

程序调用请直接传独立参数，按 UTF-8 读取 JSON。设置错误或生成失败时返回非零退出码和 `error`。HTTP 401 检查密钥，404 检查基础地址及模型 ID，429 检查限流与余额。若已发出请求，请核对记录再决定是否重试。

## 开发验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试用临时目录、模拟端点和真实 MCP stdio 客户端，不使用现有密钥或消耗云端额度。
