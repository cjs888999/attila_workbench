param(
    [int]$Port = 8765,
    [switch]$OpenBrowser,
    [string]$PythonExe = ''
)

$ErrorActionPreference = "Stop"
$configPath = Join-Path $PSScriptRoot 'config.local.json'
$py = $PythonExe

if (-not $py -and (Test-Path -LiteralPath $configPath)) {
    try {
        $cfg = (Get-Content -LiteralPath $configPath -Raw -Encoding UTF8) | ConvertFrom-Json
        if ($cfg.python_exe) { $py = [string]$cfg.python_exe }
    } catch {
        # Invalid local config is reported by the server; keep trying other Python candidates.
    }
}

if (-not $py) { $py = $env:ATTILA_WORKBENCH_PYTHON }
if (-not $py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}
if (-not $py) {
    $cmd = Get-Command python3.12 -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}
if (-not $py) {
    try {
        $resolved = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved) { $py = ($resolved | Select-Object -First 1).ToString().Trim() }
    } catch { }
}
if (-not $py) { $py = 'python' }

if ($OpenBrowser) {
    Start-Process "http://127.0.0.1:$Port/"
}

& $py (Join-Path $PSScriptRoot "server.py") --port $Port
