[CmdletBinding()]
param(
    [string]$ModelId = "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
    [string]$Revision = "main",
    [string]$ModelDirectory = "",
    [string]$VoiceStoreDirectory = "",
    [string]$Device = "cuda:0",
    [string]$DType = "bfloat16",
    [string]$ListenAddress = "127.0.0.1",
    [int]$Port = 8765,
    [string]$TorchIndexUrl = "https://download.pytorch.org/whl/cu128",
    [switch]$SkipDependencyInstall,
    [switch]$DownloadOnly,
    [switch]$CheckModelOnly,
    [switch]$ForceModelDownload,
    [switch]$SelfTest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ProgressPreference = "Continue"

$BackendRoot = $PSScriptRoot
$VirtualEnvironment = Join-Path $BackendRoot ".venv"
$VirtualPython = Join-Path $VirtualEnvironment "Scripts\python.exe"
$LauncherLogDirectory = Join-Path $BackendRoot "launcher-logs"
$LauncherLogPath = Join-Path $LauncherLogDirectory "latest.log"
$WebRoot = Join-Path $BackendRoot "web"
$WebPackagePath = Join-Path $WebRoot "package.json"
$WebDistIndex = Join-Path $WebRoot "dist\index.html"
if ([string]::IsNullOrWhiteSpace($ModelDirectory)) {
    $ModelDirectoryName = ($ModelId -replace '\\', '/').TrimEnd('/').Split('/')[-1]
    if ([string]::IsNullOrWhiteSpace($ModelDirectoryName)) {
        throw "无法根据 ModelId 推导本地模型目录，请显式指定 -ModelDirectory。"
    }
    $ModelDirectory = Join-Path (Join-Path $BackendRoot "models") $ModelDirectoryName
}
$ModelDirectory = [System.IO.Path]::GetFullPath($ModelDirectory)
if ([string]::IsNullOrWhiteSpace($VoiceStoreDirectory)) {
    $VoiceStoreDirectory = Join-Path (Join-Path $BackendRoot "voice-store") (Split-Path $ModelDirectory -Leaf)
}
$VoiceStoreDirectory = [System.IO.Path]::GetFullPath($VoiceStoreDirectory)

function Write-Step([string]$Message) {
    Write-Host "`n[Qwen TTS] $Message" -ForegroundColor Cyan
}

function Initialize-HuggingFaceDownloadEnvironment {
    $HasProxy = (-not [string]::IsNullOrWhiteSpace($env:HTTPS_PROXY)) -or
        (-not [string]::IsNullOrWhiteSpace($env:HTTP_PROXY))
    if ($HasProxy -and [string]::IsNullOrWhiteSpace($env:HF_HUB_DISABLE_XET)) {
        $env:HF_HUB_DISABLE_XET = "1"
        Write-Host "检测到 HTTP(S) 代理：默认禁用 Xet，改用可恢复的普通 Hub 下载。" -ForegroundColor Yellow
    }
    if ([string]::IsNullOrWhiteSpace($env:HF_HUB_DOWNLOAD_TIMEOUT)) {
        $env:HF_HUB_DOWNLOAD_TIMEOUT = "600"
    }
    if ([string]::IsNullOrWhiteSpace($env:QWEN_TTS_DOWNLOAD_WORKERS)) {
        $env:QWEN_TTS_DOWNLOAD_WORKERS = if ($HasProxy) { "1" } else { "4" }
    }
    if ([string]::IsNullOrWhiteSpace($env:QWEN_TTS_DOWNLOAD_SOURCE)) {
        $env:QWEN_TTS_DOWNLOAD_SOURCE = if ($HasProxy) { "modelscope" } else { "huggingface" }
    }
    if ($env:QWEN_TTS_DOWNLOAD_SOURCE -notin @("huggingface", "modelscope")) {
        throw "QWEN_TTS_DOWNLOAD_SOURCE 必须是 huggingface 或 modelscope。"
    }
}

function Invoke-Checked([string]$FilePath, [string[]]$Arguments, [string]$FailureMessage) {
    # Windows PowerShell 5.1 promotes native stderr output to an ErrorRecord
    # when ErrorActionPreference is Stop. qwen-tts writes optional SoX and
    # flash-attn warnings to stderr even when Python exits successfully, so
    # native process success must be decided by its exit code instead.
    $PreviousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        & $FilePath @Arguments
        $ProcessExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
    if ($ProcessExitCode -ne 0) {
        throw "$FailureMessage（退出码：$ProcessExitCode）"
    }
}

function New-BackendVirtualEnvironment {
    Write-Step "首次运行：创建 Python 虚拟环境"
    $Created = $false
    if (Get-Command "py" -ErrorAction SilentlyContinue) {
        foreach ($Version in @("3.11", "3.10", "3.12")) {
            & py "-$Version" -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 13) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                Invoke-Checked "py" @("-$Version", "-m", "venv", $VirtualEnvironment) "无法使用 Python $Version 创建虚拟环境"
                $Created = $true
                break
            }
        }
    }
    if (-not $Created -and (Get-Command "python" -ErrorAction SilentlyContinue)) {
        & python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 13) else 1)"
        if ($LASTEXITCODE -eq 0) {
            Invoke-Checked "python" @("-m", "venv", $VirtualEnvironment) "无法创建 Python 虚拟环境"
            $Created = $true
        }
    }
    if (-not $Created) {
        throw "没有找到 Python 3.10、3.11 或 3.12。推荐安装 64 位 Python 3.11 后重新运行。"
    }
}

function Test-WebConsoleNeedsBuild {
    if (-not (Test-Path -LiteralPath $WebDistIndex -PathType Leaf)) {
        return $true
    }
    $BuildTime = (Get-Item -LiteralPath $WebDistIndex).LastWriteTimeUtc
    $Inputs = @(
        (Join-Path $WebRoot "package.json"),
        (Join-Path $WebRoot "package-lock.json"),
        (Join-Path $WebRoot "index.html"),
        (Join-Path $WebRoot "vite.config.ts"),
        (Join-Path $WebRoot "tsconfig.json")
    )
    $SourceRoot = Join-Path $WebRoot "src"
    if (Test-Path -LiteralPath $SourceRoot -PathType Container) {
        $Inputs += Get-ChildItem -LiteralPath $SourceRoot -Recurse -File | Select-Object -ExpandProperty FullName
    }
    foreach ($InputPath in $Inputs) {
        if ((Test-Path -LiteralPath $InputPath -PathType Leaf) -and
            (Get-Item -LiteralPath $InputPath).LastWriteTimeUtc -gt $BuildTime) {
            return $true
        }
    }
    return $false
}

function Build-WebConsoleIfNeeded {
    if (-not (Test-Path -LiteralPath $WebPackagePath -PathType Leaf)) {
        throw "缺少网页控制台：web\package.json"
    }
    if (-not (Test-WebConsoleNeedsBuild)) {
        Write-Host "网页控制台已是最新版本。" -ForegroundColor Green
        return
    }

    $Npm = Get-Command "npm.cmd" -ErrorAction SilentlyContinue
    if (-not $Npm) {
        throw "网页控制台需要构建，但没有找到 npm。请安装 Node.js 20 或更高版本，或提供已构建的 web\dist。"
    }
    Push-Location $WebRoot
    try {
        if (-not (Test-Path -LiteralPath (Join-Path $WebRoot "node_modules") -PathType Container)) {
            if ($SkipDependencyInstall) {
                throw "网页依赖尚未安装，但指定了 -SkipDependencyInstall。"
            }
            Write-Step "首次运行：安装网页控制台依赖"
            if (Test-Path -LiteralPath (Join-Path $WebRoot "package-lock.json") -PathType Leaf) {
                Invoke-Checked $Npm.Source @("ci", "--no-audit", "--no-fund") "安装网页控制台依赖失败"
            }
            else {
                Invoke-Checked $Npm.Source @("install", "--no-audit", "--no-fund") "安装网页控制台依赖失败"
            }
        }
        Write-Step "构建网页控制台"
        Invoke-Checked $Npm.Source @("run", "build") "构建网页控制台失败"
    }
    finally {
        Pop-Location
    }
    if (-not (Test-Path -LiteralPath $WebDistIndex -PathType Leaf)) {
        throw "网页控制台构建结束，但缺少 web\dist\index.html。"
    }
}

New-Item -ItemType Directory -Path $LauncherLogDirectory -Force | Out-Null
$TranscriptStarted = $false
try {
    Start-Transcript -Path $LauncherLogPath -Force | Out-Null
    $TranscriptStarted = $true
}
catch {
    Write-Warning "无法创建启动日志，将继续在当前窗口输出。"
}

Push-Location $BackendRoot
try {
    if ($Port -lt 1 -or $Port -gt 65535) {
        throw "端口必须在 1 到 65535 之间，当前值：$Port"
    }

    Initialize-HuggingFaceDownloadEnvironment

    if ($SelfTest) {
        Write-Step "执行一键启动入口自检"
        $RequiredFiles = @(
            "pyproject.toml",
            "src\qwen_tts_backend\main.py",
            "src\qwen_tts_backend\model_store.py",
            "web\package.json"
        )
        foreach ($RequiredFile in $RequiredFiles) {
            if (-not (Test-Path -LiteralPath (Join-Path $BackendRoot $RequiredFile) -PathType Leaf)) {
                throw "自检失败，缺少文件：$RequiredFile"
            }
        }
        Write-Host "DOWNLOAD_POLICY_OK：source=$env:QWEN_TTS_DOWNLOAD_SOURCE，xet=$env:HF_HUB_DISABLE_XET，workers=$env:QWEN_TTS_DOWNLOAD_WORKERS，timeout=$env:HF_HUB_DOWNLOAD_TIMEOUT" -ForegroundColor Green
        Write-Host "SELF_TEST_OK：CMD、PowerShell 和后端目录结构可用。" -ForegroundColor Green
        exit 0
    }

    if (-not (Test-Path -LiteralPath $VirtualPython -PathType Leaf)) {
        New-BackendVirtualEnvironment
    }

    & $VirtualPython -c "import sys; print(f'使用 Python {sys.version.split()[0]}：{sys.executable}')"
    if ($LASTEXITCODE -ne 0) {
        throw "现有 .venv 无法运行。请删除 Services/QwenTTSBackend/.venv 后重新执行一键启动。"
    }

    $RuntimeProbe = "import fastapi, hf_xet, huggingface_hub, modelscope, numpy, pydantic, qwen_tts, torch, uvicorn"
    $PreviousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        & $VirtualPython -c $RuntimeProbe 2>$null
        $RuntimeReady = $LASTEXITCODE -eq 0
    }
    finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
    if (-not $RuntimeReady) {
        if ($SkipDependencyInstall) {
            throw "运行依赖不完整，但指定了 -SkipDependencyInstall。"
        }
        Write-Step "安装或补齐后端运行依赖"
        Invoke-Checked $VirtualPython @("-m", "pip", "install", "--upgrade", "pip") "升级 pip 失败"

        & $VirtualPython -c "import torch" 2>$null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "安装支持 RTX 50 系列的 PyTorch CUDA 12.8 版本：$TorchIndexUrl"
            Invoke-Checked $VirtualPython @("-m", "pip", "install", "torch", "--index-url", $TorchIndexUrl) "安装 PyTorch 失败"
        }
        Invoke-Checked $VirtualPython @("-m", "pip", "install", "-e", ".[qwen]") "安装 Qwen TTS 后端依赖失败"
    }

    Invoke-Checked $VirtualPython @("-c", $RuntimeProbe) "Qwen TTS 运行依赖仍不完整"

    if (-not $DownloadOnly -and $Device.ToLowerInvariant().StartsWith("cuda")) {
        Write-Step "检查 CUDA 和显卡可用性"
        & $VirtualPython -c "import torch; raise SystemExit(0 if torch.version.cuda else 4)"
        if ($LASTEXITCODE -ne 0 -and -not $SkipDependencyInstall) {
            Write-Host "检测到 CPU 版 PyTorch，自动替换为 CUDA 12.8 版本。"
            Invoke-Checked $VirtualPython @("-m", "pip", "install", "--upgrade", "--force-reinstall", "torch", "--index-url", $TorchIndexUrl) "替换 CUDA 版 PyTorch 失败"
        }
        & $VirtualPython -c "import torch, sys; print('PyTorch:', torch.__version__); print('CUDA:', torch.version.cuda); print('GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else '不可用'); raise SystemExit(0 if torch.cuda.is_available() else 3)"
        if ($LASTEXITCODE -ne 0) {
            throw "当前 PyTorch 无法使用 CUDA。请更新 NVIDIA 驱动；如果安装了 CPU 版 torch，请删除 .venv 后重新运行本脚本。"
        }
    }

    Write-Step "检查本地 Qwen3-TTS 模型"
    $ModelArguments = @(
        "-m", "qwen_tts_backend.model_store",
        "--repo-id", $ModelId,
        "--revision", $Revision,
        "--local-dir", $ModelDirectory
    )
    if ($CheckModelOnly) {
        $ModelArguments += "--check-only"
    }
    if ($ForceModelDownload) {
        $ModelArguments += "--force-download"
    }
    Invoke-Checked $VirtualPython $ModelArguments "本地模型检查或下载失败"
    Write-Host "模型目录：$ModelDirectory" -ForegroundColor Green
    Write-Host "声音库目录：$VoiceStoreDirectory" -ForegroundColor Green

    if ($DownloadOnly -or $CheckModelOnly) {
        Write-Host "模型准备完成，未启动服务器。" -ForegroundColor Green
        exit 0
    }

    Build-WebConsoleIfNeeded

    try {
        $ExistingHealth = Invoke-RestMethod -Uri "http://$ListenAddress`:$Port/health" -TimeoutSec 2
        if ($ExistingHealth.live -eq $true) {
            Write-Host "TTS 服务已经在 http://$ListenAddress`:$Port 运行，无需重复启动。" -ForegroundColor Green
            exit 0
        }
    }
    catch {
        # 没有可用的同类健康接口，继续启动并让 uvicorn 检查端口。
    }

    $env:QWEN_TTS_MODEL_ID = $ModelDirectory
    $env:QWEN_TTS_VOICE_STORE = $VoiceStoreDirectory
    $env:QWEN_TTS_DEVICE = $Device
    $env:QWEN_TTS_DTYPE = $DType
    $env:QWEN_TTS_HOST = $ListenAddress
    $env:QWEN_TTS_PORT = $Port.ToString()
    $env:HF_HUB_OFFLINE = "1"
    $env:TRANSFORMERS_OFFLINE = "1"
    $env:PYTHONUTF8 = "1"

    Write-Step "启动 Qwen3-TTS 服务"
    Write-Host "网页控制台：http://$ListenAddress`:$Port/"
    Write-Host "HTTP 健康检查：http://$ListenAddress`:$Port/health"
    Write-Host "UE WebSocket：ws://$ListenAddress`:$Port/v1/tts/stream"
    Write-Host "按 Ctrl+C 停止服务。`n"
    Invoke-Checked $VirtualPython @("-m", "qwen_tts_backend.main") "TTS 服务异常退出"
}
catch {
    Write-Host "`n[Qwen TTS 启动失败] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "完整启动记录：$LauncherLogPath" -ForegroundColor Yellow
    exit 1
}
finally {
    Pop-Location
    if ($TranscriptStarted) {
        try {
            Stop-Transcript | Out-Null
        }
        catch {
            # 退出阶段不让日志关闭失败覆盖原始退出码。
        }
    }
}
