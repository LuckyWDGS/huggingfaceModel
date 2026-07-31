# Qwen3-TTS Backend

Local FastAPI service for `Qwen/Qwen3-TTS-12Hz-0.6B-Base`. It accepts the
frozen WebSocket v1 protocol in `../../Docs/StreamingTTSProtocol.md`, performs
complete-wave inference per committed text segment on one serialized worker,
and emits ordered 24 kHz mono PCM16 binary frames for Unreal Engine.

The production default is always the real Qwen adapter. There is no synthetic
audio fallback: missing CUDA, model dependencies, model files, or a registered
reference voice produce explicit unavailable/error responses. Deterministic
adapters exist only in `tests/`.

## Windows 一键启动

双击 `Start-QwenTTS.cmd` 即可。脚本会自动：

1. 创建或复用 `.venv`；
2. 安装缺失的后端、Qwen TTS 和 PyTorch CUDA 依赖；
3. 检查 `models/Qwen3-TTS-12Hz-0.6B-Base/`；
4. 本地模型缺失或下载未完成时，从 Hugging Face 自动续传；
5. 检查并按需构建 `web/` 下的 Vue 3 控制台；
6. 下载完成后强制使用本地模型，以离线模式启动 `127.0.0.1:8765`。

模型仓库约 2.34 GiB，首次运行时间取决于网络和磁盘速度。Qwen 依赖同时包含 Hugging Face Hub、`hf-xet` 和 ModelScope；一键启动会在缺失时自动补装。下载完成标记、模型权重和下载缓存都位于 `models/`，并已被 `.gitignore` 排除。公开模型通常不需要 Token；如网络环境或模型权限要求认证，只在当前进程设置 `HF_TOKEN` 或 `MODELSCOPE_API_TOKEN`，不要把 Token 写入脚本或仓库。

如访问 Hugging Face 必须经过代理，应在启动当前 PowerShell/CMD 进程前设置标准的 `HTTPS_PROXY`（必要时同时设置 `HTTP_PROXY`），例如 `$env:HTTPS_PROXY="http://127.0.0.1:7890"`，然后再运行启动器。不要把代理凭据、Token 或内网地址提交到仓库。`hf-xet` 能改善受支持的大文件传输，但不能替代可达的网络、代理或磁盘空间；下载中断后重新运行会继续检查并补全本地快照。

下载源由 `QWEN_TTS_DOWNLOAD_SOURCE` 控制，只接受 `huggingface` 或 `modelscope`。用户显式设置时优先；否则检测到 `HTTP_PROXY` 或 `HTTPS_PROXY` 时默认使用 ModelScope，直连默认使用 Hugging Face。ModelScope 的 `main` 会映射到官方仓库的 `master`，但本地完成标记仍记录统一的 Hugging Face `repo_id` 与 `main`，并根据实际文件字节写入 SHA-256 清单和快照指纹。

代理连接还会应用安全默认策略：如果用户没有显式设置 `HF_HUB_DISABLE_XET`，启动器设置为 `1`，避免部分本地代理下 Xet 多连接长期无磁盘 I/O；如果没有显式设置 `HF_HUB_DOWNLOAD_TIMEOUT`，默认使用 `600` 秒。下载并发通过 `QWEN_TTS_DOWNLOAD_WORKERS` 控制，必须是 `1` 到 `16` 的整数；代理下默认 `1`，直连默认 `4`。高级用户可以在启动前显式设置这些环境变量覆盖默认策略。

严格有效的完成标记优先于下载缓存状态，因此旧 Hugging Face `.cache` 中无关的 `.incomplete` 文件不会令已经通过文件大小、SHA-256 和快照指纹校验的模型失效。没有严格标记时仍采用 fail-closed：普通 Hugging Face 本地缓存存在未完成分片就不会被提升为完整模型；ModelScope 成功返回后则从实际落盘文件重新建立严格标记并再次校验。

常用命令：

```powershell
# 只下载/补全模型，不启动服务器
.\Start-QwenTTS.ps1 -DownloadOnly

# 只检查本地模型，绝不联网
.\Start-QwenTTS.ps1 -CheckModelOnly -SkipDependencyInstall

# 使用自定义模型目录
.\Start-QwenTTS.ps1 -ModelDirectory "D:\AIModels\Qwen3-TTS-0.6B-Base"
```

RTX 50 系列默认从 PyTorch CUDA 12.8 索引安装 `torch`。如目标机器需要其他版本，可通过 `-TorchIndexUrl` 覆盖。服务器在前台运行，按 `Ctrl+C` 安全停止。

CMD 入口在服务器正常结束或启动失败后都会保留窗口，不会再无提示闪退。完整的最近一次启动记录位于 `launcher-logs/latest.log`。如需在不安装依赖、不下载模型的情况下检查双击入口，可运行：

```powershell
.\Start-QwenTTS.cmd -SelfTest
```

启动成功后，在浏览器打开 `http://127.0.0.1:8765/`。网页源代码位于
`web/src/`，生产构建位于 `web/dist/`。当 `dist` 已是最新版本时，目标机器
不需要 Node.js；只有构建产物缺失或网页源码更新时，启动器才会要求 Node.js
20+ 并自动安装依赖、重新构建。

Keep the service bound to loopback or place it behind an authenticated TLS
gateway. The default `127.0.0.1` binding is deliberate; the API is not intended
to be exposed unauthenticated to a public network.

## Install

Use Python 3.10 or 3.11 for the Qwen runtime (the lightweight protocol tests
also run on Python 3.12):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[qwen]"
```

For development tests:

```powershell
python -m pip install -e ".[test]"
python -m pytest
```

Start the service:

```powershell
qwen-tts-backend
```

The first voice registration or synthesis request lazily loads the model.
`GET /health` reports `cold`, `ready`, or `unavailable` without pretending a
missing runtime is healthy. `live` only means the HTTP process is responding;
clients must require `ready: true` before submitting speech. Missing Torch/Qwen
packages are detectable immediately. Before the first load attempt, `cold`
means CUDA and model readiness have not yet been proven; an unavailable CUDA
device or model-load failure then changes the state to `unavailable` with an
explicit message.

## Configuration

Environment variables use the `QWEN_TTS_` prefix:

| Variable | Default |
| --- | --- |
| `QWEN_TTS_MODEL_ID` | `Qwen/Qwen3-TTS-12Hz-0.6B-Base` |
| `QWEN_TTS_DEVICE` | `cuda:0` |
| `QWEN_TTS_DTYPE` | `bfloat16` |
| `QWEN_TTS_HOST` | `127.0.0.1` |
| `QWEN_TTS_PORT` | `8765` |
| `QWEN_TTS_MAX_PENDING_SEGMENTS` | `8` |
| `QWEN_TTS_MAX_GLOBAL_JOBS` | `64` |
| `QWEN_TTS_PCM_CHUNK_SAMPLES` | `4096` |
| `QWEN_TTS_BACKPRESSURE_RETRY_AFTER_MS` | `100` |
| `QWEN_TTS_MAX_CACHED_VOICES` | `32` |
| `QWEN_TTS_MAX_REFERENCE_UPLOAD_BYTES` | `20000000` |
| `QWEN_TTS_WEB_CONSOLE_ENABLED` | `true` |
| `QWEN_TTS_WEB_CONSOLE_DIST` | `web/dist` |

## 网页控制台

控制台与 UE 使用同一个 `8765` 端口、声音库和冻结的 WebSocket v1 协议，
不包含第二套后端。它提供服务概览、声音注册/试听/删除、HTTP TTS、流式调试
和 API/UE 接入指南。生产环境由 FastAPI 直接托管 `web/dist/`。

前端开发与验证：

```powershell
cd web
npm install
npm run dev
npm run typecheck
npm test
npm run build
```

默认仅监听回环地址且没有鉴权；不要直接暴露到公网。局域网部署应先增加
鉴权与 TLS。

## HTTP API

Register an authorized reference voice as a multipart upload. The backend does
not accept client-supplied filesystem paths or remote URLs. Uploads are
validated, bounded, passed through a private temporary file, then deleted;
prepared prompts are cached in a bounded in-memory LRU and atomically persisted:

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/voices `
  -F "voice_id=npc_01" `
  -F "reference_text=参考音频里准确说出的文字。" `
  -F "reference_audio=@D:/voices/npc_01.wav;type=audio/wav"
```

List the voice IDs currently held by this process:

```http
GET /v1/voices
```

```json
{
  "count": 2,
  "voices": [
    {"voice_id": "npc_01"},
    {"voice_id": "narrator"}
  ]
}
```

The list is an in-memory snapshot ordered from least-recently used to
most-recently used. Registering an existing `voice_id` replaces its cached
prompt without duplicating the entry.

Read safe metadata or permanently delete one voice:

```http
GET /v1/voices/{voice_id}
DELETE /v1/voices/{voice_id}
```

Deletion removes durable storage before memory. If disk deletion fails, the
API returns `503 voice_delete_failed` and keeps the in-memory voice unchanged.
An already-started WebSocket turn retains its prompt snapshot and can finish;
new turns cannot select the deleted ID.

Successful registrations are atomically persisted under
`voice-store/Qwen3-TTS-12Hz-0.6B-Base/` by default and restored automatically
on restart. Each model uses a separate subdirectory because a prompt extracted
by 1.7B is not compatible with 0.6B. Override the location with
`QWEN_TTS_VOICE_STORE`; set `QWEN_TTS_VOICE_STORE_ENABLED=false` only when
durability is intentionally disabled. The original reference WAV remains a
temporary upload and is deleted after prompt extraction—it is never copied to
the store.

Stored prompts contain speaker-derived tensors and therefore remain sensitive
biometric data even without the WAV. Protect and back up the directory using
the same policy as private voice recordings; it is excluded from Git. Files
use a backend-owned, checksum-verified schema and are loaded with Torch's
restricted `weights_only=True` mode. The API never accepts prompt files from a
client. Model ID, an SHA-256 fingerprint computed from the actual local model
files, Qwen TTS version, Torch version, schema, and checksum must all match.
The backend recomputes local file hashes instead of trusting the fingerprint
recorded in the launcher marker, so replacing a model under the same directory
cannot silently reuse an incompatible prompt. Incomplete local models fail
closed when persistence is enabled. Incompatible, damaged, or modified entries
are skipped and reported in `/health` instead of crashing startup. Upgrading
the model or runtime can therefore require registering the voice again.

The launcher completion marker also records and validates an SHA-256 value for
every model file. A marker created by an older backend is upgraded after the
local Hugging Face cache is checked; the normal one-click path does not need to
download already cached weights again. Hashing several GiB of weights adds a
short disk verification step at startup in exchange for strict prompt/model
isolation.

The persisted order follows registration/update time. Runtime use updates the
in-memory LRU order only. When capacity is exceeded, the least-recently used
entry is removed from both memory and disk so it cannot reappear after restart.
Startup recovery is also bounded by `QWEN_TTS_MAX_CACHED_VOICES`; it never keeps
every stored prompt in memory before applying that limit.

Generate a complete WAV fallback response:

```http
POST /v1/tts
Content-Type: application/json

{"voice_id":"npc_01","text":"你好。","language":"Chinese"}
```

WebSocket clients connect to `/v1/tts/stream`. Audio is not base64 encoded.
Reference audio contents and transcripts are never returned by the API.
All JSON generation, segment, and sequence IDs are base-10 strings. This
preserves uint64 precision across Unreal's JSON number implementation.

The official Qwen wrapper currently returns a complete waveform for each
committed segment. This service pipelines short segments and streams their PCM
chunks; it does not claim token-by-token acoustic generation inside one model
call. Real-model quality, first-audio latency, GPU memory, and throughput must
be benchmarked on the target CUDA machine with an authorized reference voice.
