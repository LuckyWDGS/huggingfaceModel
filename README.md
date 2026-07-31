# Qwen3-TTS 数字人语音方案

这是一个面向数字人 Demo 的本地 TTS 工程，包含：

- 基于 FastAPI 的 Qwen3-TTS HTTP / WebSocket 后端；
- Vue 3 中文网页控制台；
- Unreal Engine 5.8 流式播放插件；
- 面向 LLM 增量文本的分段提交、取消、背压和顺序校验；
- 可持久化的参考声音库。

默认模型为 `Qwen/Qwen3-TTS-12Hz-0.6B-Base`。模型权重、声音样本、声音 Prompt、生成音频、缓存和日志均不上传到 GitHub。

## Windows 一键启动

1. 安装 Python 3.10 或 3.11、Node.js 20+，并准备支持 CUDA 的 NVIDIA 显卡驱动。
2. 进入 `Backend`，双击 `Start-QwenTTS.cmd`。
3. 首次运行会自动创建 `.venv`、安装 Python/前端依赖、下载约 2.34 GiB 的模型并构建网页。
4. 启动完成后打开 <http://127.0.0.1:8765/>。

模型下载中断后可以重新运行启动器继续检查和补全。可用 `QWEN_TTS_DOWNLOAD_SOURCE=huggingface` 或 `modelscope` 显式选择下载源；检测到代理时默认使用 ModelScope。

常用地址：

| 用途 | 地址 |
| --- | --- |
| 网页控制台 | `http://127.0.0.1:8765/` |
| 健康检查 | `http://127.0.0.1:8765/health` |
| 声音列表 | `http://127.0.0.1:8765/v1/voices` |
| HTTP 合成 | `POST http://127.0.0.1:8765/v1/tts` |
| UE / 浏览器流式接口 | `ws://127.0.0.1:8765/v1/tts/stream` |

详细参数和故障排查见 [Backend/README.md](Backend/README.md)，协议定义见 [Docs/StreamingTTSProtocol.md](Docs/StreamingTTSProtocol.md)。

## 声音库

`Base` 模型通过参考 WAV 和对应原文注册声音。请只使用自己录制或明确获得授权的声音素材。

注册成功后，后端把模型提取的 Prompt 保存到本机 `Backend/voice-store/<模型名>/`，服务重启时自动恢复，不需要每次重新上传 WAV。声音库包含敏感的说话人特征，已经被 Git 忽略，也不应公开分发。

网页控制台可以注册、遍历、试听和删除声音；API 可通过 `GET /v1/voices` 获取所有可用 `voice_id`。

## Unreal Engine 5.8

把 `Plugins/StreamingTTS` 复制到 UE 项目的 `Plugins` 目录后重新生成项目文件并编译。

插件包含两个模块：

- `StreamingTTS`：WebSocket 传输、协议校验、PCM16 缓冲和程序化播放；
- `StreamingTTSLLMBridge`：把 `MultiProviderLLM` 的文本分段接到 TTS，自动处理结束和打断。

当前插件描述文件启用了 `MultiProviderLLM` 依赖。若项目没有该插件，请移除 `StreamingTTSLLMBridge` 模块及描述文件中的 `MultiProviderLLM` 依赖，只保留独立的 `StreamingTTS` 模块。具体蓝图接法见 [Plugins/StreamingTTS/README.md](Plugins/StreamingTTS/README.md)。所有蓝图可见的主要变量、函数和事件均提供中文显示名和用途提示。

## 工作方式

当前官方 Qwen 包会为每个已提交的短文本段生成完整波形，因此这里是“LLM 文本分段流水线式流式播放”，不是声学 Token 级的真流式推理。GPU 较弱时，应让 LLM 尽早按标点提交较短句子，并合理设置 UE 播放预缓冲。

```text
LLM 增量文本 -> 短句聚合 -> WebSocket segment.commit
             -> Qwen3-TTS 单段推理 -> PCM16 分块
             -> UE 程序化音频队列 -> 数字人播放
```

## 开发测试

后端：

```powershell
cd Backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[test]"
.venv\Scripts\python.exe -m pytest -q
```

网页：

```powershell
cd Backend\web
npm install
npm run typecheck
npm test
npm run build
```

服务默认只监听 `127.0.0.1`，没有公网鉴权。不要直接暴露到互联网；局域网或生产部署前应增加认证、TLS、访问控制和速率限制。

## 仓库内容

```text
Backend/                 FastAPI、Vue 3、一键启动器和测试
Docs/                    WebSocket/PCM 协议
Plugins/StreamingTTS/    UE 5.8 Runtime 插件源码
```

Qwen 模型和相关代码受其各自上游许可证约束。本仓库未附带模型权重。
