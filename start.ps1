param(
    [int]$Port = 8765,
    [switch]$OpenBrowser
)

# 启动 Attila 数据工作台。导入快照在页面里操作，需要 RPFM。
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = "C:\Users\chenj\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

if ($OpenBrowser) {
    Start-Process "http://127.0.0.1:$Port/"
}

& $py (Join-Path $PSScriptRoot "server.py") --port $Port
