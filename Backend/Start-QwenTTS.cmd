@echo off
setlocal
title Qwen3-TTS Server
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-QwenTTS.ps1" %*
set "QWEN_TTS_EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%QWEN_TTS_EXIT_CODE%"=="0" (
  echo Qwen3-TTS failed to start. Read the error above or launcher-logs\latest.log.
) else (
  echo Qwen3-TTS process finished normally.
)
echo This window will stay open so you can read the result.
pause
exit /b %QWEN_TTS_EXIT_CODE%
