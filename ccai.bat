
---

# 2) Scripts MAJ (avec tests STT/TTS)

## 2.1 `ccai.bat` (Windows) — MAJ
Remplace ton script par celui-ci (ou ajuste seulement la section `:test`) :

```bat
@echo off
setlocal ENABLEDELAYEDEXPANSION

REM ==============================
REM CallCenter-AI Docker Runbook
REM Usage:
REM   ccai.bat up | down | restart | status | test
REM ==============================

set "COMPOSE=docker compose"
set "ASTERISK_CONTAINER=asterisk"

set "VOICEGW_HEALTH=http://127.0.0.1:9100/health"
set "STT_HEALTH=http://127.0.0.1:8000/health"
set "TTS_HEALTH=http://127.0.0.1:8001/health"

if "%~1"=="" goto :help

if /I "%~1"=="up" goto :up
if /I "%~1"=="down" goto :down
if /I "%~1"=="restart" goto :restart
if /I "%~1"=="status" goto :status
if /I "%~1"=="test" goto :test

goto :help

:up
echo [ccai] Starting containers...
%COMPOSE% up -d
if errorlevel 1 (
  echo [ccai] ERROR: docker compose up failed
  exit /b 1
)
goto :test

:down
echo [ccai] Stopping containers...
%COMPOSE% down
if errorlevel 1 (
  echo [ccai] ERROR: docker compose down failed
  exit /b 1
)
echo [ccai] Done.
exit /b 0

:restart
echo [ccai] Restarting containers...
%COMPOSE% down
if errorlevel 1 (
  echo [ccai] ERROR: docker compose down failed
  exit /b 1
)
%COMPOSE% up -d
if errorlevel 1 (
  echo [ccai] ERROR: docker compose up failed
  exit /b 1
)
goto :test

:status
echo [ccai] docker compose ps
%COMPOSE% ps
echo.
echo [ccai] Asterisk basic checks (if container exists)...
docker ps --format "{{.Names}}" | findstr /I /C:"%ASTERISK_CONTAINER%" >nul
if errorlevel 1 (
  echo [ccai] WARN: container "%ASTERISK_CONTAINER%" not found
  exit /b 0
)

docker exec -it %ASTERISK_CONTAINER% asterisk -rx "core show uptime"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "pjsip show transports"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "pjsip show endpoints"
exit /b 0

:test
echo.
echo [ccai] Running health checks...

REM ---- Voice Gateway health
echo [ccai] Checking voice-gateway: %VOICEGW_HEALTH%
curl.exe -s --fail "%VOICEGW_HEALTH%" || (
  echo.
  echo [ccai] ERROR: voice-gateway health failed
  exit /b 1
)
echo.
echo [ccai] OK: voice-gateway healthy

REM ---- STT health (8000)
echo.
echo [ccai] Checking STT: %STT_HEALTH%
curl.exe -s --fail "%STT_HEALTH%" || (
  echo.
  echo [ccai] ERROR: STT health failed on %STT_HEALTH%
  exit /b 1
)
echo.
echo [ccai] OK: STT healthy

REM ---- TTS health (8001)
echo.
echo [ccai] Checking TTS: %TTS_HEALTH%
curl.exe -s --fail "%TTS_HEALTH%" || (
  echo.
  echo [ccai] ERROR: TTS health failed on %TTS_HEALTH%
  exit /b 1
)
echo.
echo [ccai] OK: TTS healthy

REM ---- Asterisk quick checks
docker ps --format "{{.Names}}" | findstr /I /C:"%ASTERISK_CONTAINER%" >nul
if errorlevel 1 (
  echo [ccai] WARN: container "%ASTERISK_CONTAINER%" not found -> skipping Asterisk checks
  exit /b 0
)

echo.
echo [ccai] Asterisk checks...
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "core show uptime"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "pjsip show transports"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "pjsip show endpoint 1001"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "pjsip show endpoint 1002"
docker exec -it %ASTERISK_CONTAINER% asterisk -rx "rtp show settings"

echo.
echo [ccai] Done.
exit /b 0

:help
echo Usage:
echo   ccai.bat up       ^| Start all containers + run tests
echo   ccai.bat down     ^| Stop all containers
echo   ccai.bat restart  ^| Restart all containers + run tests
echo   ccai.bat status   ^| Show compose status + Asterisk summary
echo   ccai.bat test     ^| Run health checks (voice-gw + stt + tts + Asterisk)
exit /b 1
