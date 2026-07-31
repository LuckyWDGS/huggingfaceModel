from __future__ import annotations

import codecs
import os
from pathlib import Path
import shutil
import subprocess

import pytest


BACKEND_ROOT = Path(__file__).resolve().parents[1]
CMD_LAUNCHER = BACKEND_ROOT / "Start-QwenTTS.cmd"
POWERSHELL_LAUNCHER = BACKEND_ROOT / "Start-QwenTTS.ps1"


def test_launcher_encodings_are_windows_powershell_compatible() -> None:
    powershell_bytes = POWERSHELL_LAUNCHER.read_bytes()
    assert powershell_bytes.startswith(codecs.BOM_UTF8)
    powershell_bytes.decode("utf-8-sig")

    cmd_text = CMD_LAUNCHER.read_bytes().decode("ascii")
    assert "powershell.exe" in cmd_text
    assert "pause" in cmd_text.lower()
    assert "exit /b %QWEN_TTS_EXIT_CODE%" in cmd_text

    powershell_text = powershell_bytes.decode("utf-8-sig")
    assert '[string]$ModelId = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"' in powershell_text
    assert "$ModelDirectoryName" in powershell_text
    assert "voice-store" in powershell_text
    assert "QWEN_TTS_VOICE_STORE" in powershell_text
    assert "import fastapi, hf_xet, huggingface_hub, modelscope" in powershell_text
    assert '".[qwen]"' in powershell_text
    assert "Initialize-HuggingFaceDownloadEnvironment" in powershell_text
    assert "HF_HUB_DISABLE_XET" in powershell_text
    assert "HF_HUB_DOWNLOAD_TIMEOUT" in powershell_text
    assert "QWEN_TTS_DOWNLOAD_WORKERS" in powershell_text
    assert "QWEN_TTS_DOWNLOAD_SOURCE" in powershell_text
    assert "Build-WebConsoleIfNeeded" in powershell_text
    assert "web\\dist\\index.html" in powershell_text
    assert "网页控制台：http://" in powershell_text


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher integration test")
def test_windows_powershell_51_self_test() -> None:
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(POWERSHELL_LAUNCHER),
            "-SelfTest",
        ],
        cwd=BACKEND_ROOT,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert b"SELF_TEST_OK" in result.stdout
    assert b"DOWNLOAD_POLICY_OK" in result.stdout
    assert (BACKEND_ROOT / "launcher-logs" / "latest.log").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher integration test")
@pytest.mark.parametrize(
    ("proxy", "explicit", "expected"),
    [
        (
            "http://127.0.0.1:7892",
            {},
            (b"source=modelscope", b"xet=1", b"workers=1", b"timeout=600"),
        ),
        (
            None,
            {},
            (b"source=huggingface", b"xet=", b"workers=4", b"timeout=600"),
        ),
        (
            "http://127.0.0.1:7892",
            {
                "HF_HUB_DISABLE_XET": "0",
                "HF_HUB_DOWNLOAD_TIMEOUT": "42",
                "QWEN_TTS_DOWNLOAD_WORKERS": "3",
                "QWEN_TTS_DOWNLOAD_SOURCE": "huggingface",
            },
            (b"source=huggingface", b"xet=0", b"workers=3", b"timeout=42"),
        ),
    ],
)
def test_launcher_download_policy_defaults_and_explicit_overrides(
    proxy: str | None,
    explicit: dict[str, str],
    expected: tuple[bytes, ...],
) -> None:
    environment = os.environ.copy()
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "HF_HUB_DISABLE_XET",
        "HF_HUB_DOWNLOAD_TIMEOUT",
        "QWEN_TTS_DOWNLOAD_WORKERS",
        "QWEN_TTS_DOWNLOAD_SOURCE",
    ):
        environment.pop(name, None)
    if proxy is not None:
        environment["HTTPS_PROXY"] = proxy
    environment.update(explicit)

    result = subprocess.run(
        [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(POWERSHELL_LAUNCHER),
            "-SelfTest",
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert b"DOWNLOAD_POLICY_OK" in result.stdout
    for marker in expected:
        assert marker in result.stdout


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher integration test")
def test_cmd_self_test_reaches_pause_and_preserves_success_code() -> None:
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", str(CMD_LAUNCHER), "-SelfTest"],
        cwd=BACKEND_ROOT,
        input=b"\r\n",
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert b"SELF_TEST_OK" in result.stdout
    assert b"This window will stay open" in result.stdout


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher integration test")
def test_cmd_invalid_port_reaches_pause_and_preserves_failure_code(
    tmp_path: Path,
) -> None:
    # Run the failure case from an isolated launcher directory. A real model
    # download may legitimately be writing the project's latest.log at the
    # same time and must not make this regression nondeterministic.
    isolated_cmd = tmp_path / CMD_LAUNCHER.name
    isolated_powershell = tmp_path / POWERSHELL_LAUNCHER.name
    shutil.copy2(CMD_LAUNCHER, isolated_cmd)
    shutil.copy2(POWERSHELL_LAUNCHER, isolated_powershell)
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", str(isolated_cmd), "-Port", "70000"],
        cwd=tmp_path,
        input=b"\r\n",
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert result.returncode != 0
    assert b"Qwen3-TTS failed to start" in result.stdout
    assert b"This window will stay open" in result.stdout

    latest_log = (tmp_path / "launcher-logs" / "latest.log").read_text(
        encoding="utf-8-sig"
    )
    assert "70000" in latest_log
    assert "启动失败" in latest_log
