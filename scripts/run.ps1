# Build the UI and start Storycut on Windows. CPU defaults.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$Root = (Get-Location).Path

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
  Write-Error "ffmpeg is required and was not found on PATH."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  Write-Error "Node.js 20 or newer is required to build the UI."
}

$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
if (-not (Test-Path ".venv")) {
  & $Python -m venv .venv
}
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

Push-Location frontend
npm ci
npm run build
Pop-Location

if (-not $env:DATA_DIR) { $env:DATA_DIR = Join-Path $Root "data" }
if (-not $env:PORT) { $env:PORT = "7860" }
if (-not $env:EPHEMERAL_DISK) { $env:EPHEMERAL_DISK = "0" }
if (-not $env:WHISPER_MODEL) { $env:WHISPER_MODEL = "tiny" }
if (-not $env:WHISPER_DEVICE) { $env:WHISPER_DEVICE = "cpu" }
if (-not $env:WHISPER_COMPUTE_TYPE) { $env:WHISPER_COMPUTE_TYPE = "int8" }
if (-not $env:DEFAULT_RESOLUTION) { $env:DEFAULT_RESOLUTION = "720p" }
if (-not $env:HF_HOME) { $env:HF_HOME = Join-Path $env:DATA_DIR "models" }
$env:HF_HUB_DISABLE_TELEMETRY = "1"

Write-Host "Storycut is starting at http://127.0.0.1:$($env:PORT)"
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port $env:PORT --app-dir backend
