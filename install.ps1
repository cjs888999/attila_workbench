[CmdletBinding()]
param(
    [string]$GameRoot = '',
    [string]$PythonExe = '',
    [string]$RpfmVersion = 'v5.3.4',
    [string]$BlenderVersion = '4.5.15',
    [string]$TwuiplugDir = '',
    [string]$ConfigPath = '',
    [switch]$CheckOnly
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$ConfigPath = if ($ConfigPath) { $ConfigPath } else { Join-Path $Root 'config.local.json' }
$script:Config = [pscustomobject]@{}
$script:Changes = New-Object System.Collections.Generic.List[string]

function Write-Section {
    param([string]$Text)
    Write-Host ""
    Write-Host "== $Text ==" -ForegroundColor Cyan
}

function Write-Status {
    param([string]$Label, [bool]$Ok, [string]$Detail = '')
    $color = if ($Ok) { 'Green' } else { 'Yellow' }
    $mark = if ($Ok) { '[OK]' } else { '[--]' }
    Write-Host ("{0} {1}: {2}" -f $mark, $Label, $Detail) -ForegroundColor $color
}

function Read-Config {
    if (-not (Test-Path -LiteralPath $ConfigPath)) {
        $script:Config = [pscustomobject]@{}
        return
    }
    try {
        $raw = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8
        $loaded = $raw | ConvertFrom-Json
        if ($null -eq $loaded) { $loaded = [pscustomobject]@{} }
        $script:Config = $loaded
    } catch {
        Write-Host "无法解析现有配置：$ConfigPath" -ForegroundColor Yellow
        Write-Host $_.Exception.Message -ForegroundColor Yellow
        $script:Config = [pscustomobject]@{}
    }
}

function Get-ConfigValue {
    param([string]$Name)
    if ($null -eq $script:Config) { return '' }
    $prop = $script:Config.PSObject.Properties[$Name]
    if ($null -eq $prop) { return '' }
    if ($null -eq $prop.Value) { return '' }
    return [string]$prop.Value
}

function Add-ConfigChange {
    param([string]$Name, [string]$Value)
    if ((Get-ConfigValue $Name) -eq $Value) { return }
    if ($script:Config.PSObject.Properties.Name -contains $Name) {
        $script:Config.$Name = $Value
    } else {
        $script:Config | Add-Member -NotePropertyName $Name -NotePropertyValue $Value
    }
    if (-not $script:Changes.Contains($Name)) { $script:Changes.Add($Name) | Out-Null }
}

function Save-Config {
    if ($CheckOnly) { return }
    if ($script:Changes.Count -eq 0) { return }
    $json = $script:Config | ConvertTo-Json -Depth 30
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($ConfigPath, $json, $utf8)
    Write-Host ("已写入本机配置：{0}（更新字段：{1}）" -f $ConfigPath, ($script:Changes -join ', ')) -ForegroundColor Green
}

function Confirm-Step {
    param([string]$Question)
    if ($CheckOnly) { return $false }
    $answer = Read-Host ("{0} [y/N]" -f $Question)
    return ($answer -match '^(y|yes|是)$')
}

function Test-PythonAt {
    param([string]$Exe)
    if (-not $Exe) { return $false }
    try {
        & $Exe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($PythonExe) { $candidates.Add($PythonExe) }
    $fromConfig = Get-ConfigValue 'python_exe'
    if ($fromConfig) { $candidates.Add($fromConfig) }
    if ($env:ATTILA_WORKBENCH_PYTHON) { $candidates.Add($env:ATTILA_WORKBENCH_PYTHON) }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    $cmd = Get-Command python3.12 -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    foreach ($candidate in $candidates) {
        if (Test-PythonAt $candidate) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        try {
            $resolved = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $resolved) {
                $resolved = ($resolved | Select-Object -First 1).ToString().Trim()
                if (Test-PythonAt $resolved) { return $resolved }
            }
        } catch { }
    }
    return ''
}

function Test-PythonPackages {
    param([string]$Python)
    if (-not $Python) { return $false }
    try {
        & $Python -c "import PIL, numpy, openpyxl" *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Install-PythonPackages {
    param([string]$Python)
    $req = Join-Path $Root 'requirements.txt'
    if (-not (Test-Path -LiteralPath $req)) {
        Write-Host "缺少 requirements.txt：$req" -ForegroundColor Yellow
        return $false
    }
    Write-Host "将安装/更新工作台 Python 依赖：Pillow、numpy、openpyxl" -ForegroundColor Yellow
    & $Python -m pip install -r $req
    if ($LASTEXITCODE -ne 0) {
        Write-Host "pip 安装失败，请检查网络或手动执行：$Python -m pip install -r $req" -ForegroundColor Red
        return $false
    }
    return (Test-PythonPackages $Python)
}

function Ensure-Python {
    $python = Find-Python
    if ($python) {
        Add-ConfigChange 'python_exe' $python
        Write-Status 'Python 3.12+' $true $python
        return $python
    }
    Write-Status 'Python 3.12+' $false '未找到'
    if ($CheckOnly) { return '' }
    Write-Host "工作台需要 Python 3.12+。可安装到本机 PATH，或安装后重新运行本脚本并传 -PythonExe。" -ForegroundColor Yellow
    if (Confirm-Step "是否用 winget 安装 Python 3.12（联网）") {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if (-not $winget) {
            Write-Host "未找到 winget，请手动安装：https://www.python.org/downloads/windows/" -ForegroundColor Yellow
            return ''
        }
        & winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        $python = Find-Python
        if ($python) {
            Add-ConfigChange 'python_exe' $python
            Write-Status 'Python 3.12+' $true $python
            return $python
        }
        Write-Host "安装后仍未找到 Python；请重开终端或手动指定 -PythonExe。" -ForegroundColor Yellow
    }
    return ''
}

function Ensure-GameRoot {
    $candidate = if ($GameRoot) { $GameRoot } else { Get-ConfigValue 'game_root' }
    if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'data\data.pack'))) {
        Add-ConfigChange 'game_root' $candidate
        Write-Status '游戏根目录' $true $candidate
        return $candidate
    }
    if ($candidate) { Write-Status '游戏根目录' $false "不含 data\data.pack：$candidate" }
    else { Write-Status '游戏根目录' $false '未配置' }
    if ($CheckOnly) { return '' }
    $entered = Read-Host "请输入 Total War: ATTILA 游戏根目录（留空跳过）"
    $entered = $entered.Trim().Trim('"')
    if ($entered -and (Test-Path -LiteralPath (Join-Path $entered 'data\data.pack'))) {
        Add-ConfigChange 'game_root' $entered
        Write-Status '游戏根目录' $true $entered
        return $entered
    }
    if ($entered) { Write-Host "该目录下没有 data\data.pack。" -ForegroundColor Yellow }
    return ''
}

function Ensure-Rpfm {
    $candidate = Get-ConfigValue 'rpfm_server_exe'
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
        Write-Status 'RPFM 服务程序' $true $candidate
        return $candidate
    }
    Write-Status 'RPFM 服务程序' $false '未找到'
    if ($CheckOnly) { return '' }
    if (-not (Confirm-Step "是否下载并解压 RPFM $RpfmVersion 到工作台 data\tools 目录（约 300 MB）")) {
        Write-Host "已跳过 RPFM。之后可在「设置」填写 rpfm_server.exe 路径。" -ForegroundColor Yellow
        return ''
    }
    try {
        $api = if ($RpfmVersion -eq 'latest') {
            'https://api.github.com/repos/Frodo45127/rpfm/releases/latest'
        } else {
            "https://api.github.com/repos/Frodo45127/rpfm/releases/tags/$RpfmVersion"
        }
        Write-Host "查询 RPFM release：$api" -ForegroundColor Cyan
        $release = Invoke-RestMethod -Uri $api -Headers @{ 'User-Agent' = 'atilamod-workbench-installer' } -TimeoutSec 60
        $asset = $release.assets | Where-Object { $_.name -match 'windows.*\.zip$' } | Sort-Object size -Descending | Select-Object -First 1
        if (-not $asset) { throw "release 中没有 Windows zip：$($release.tag_name)" }
        $dest = Join-Path $Root ("data\tools\rpfm-" + ($release.tag_name -replace '[^A-Za-z0-9._-]', '_'))
        if (Test-Path -LiteralPath $dest) {
            if (-not (Confirm-Step "目标目录已存在，是否覆盖：$dest")) { return '' }
            Remove-Item -LiteralPath $dest -Recurse -Force
        }
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        $tmp = Join-Path ([IO.Path]::GetTempPath()) $asset.name
        Write-Host ("下载 {0}（{1:N1} MB）…" -f $asset.name, ($asset.size / 1MB)) -ForegroundColor Yellow
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $tmp -UseBasicParsing -TimeoutSec 1800
        if ((Get-Item -LiteralPath $tmp).Length -lt 50MB) { throw "下载文件异常：$tmp" }
        Write-Host "解压 RPFM…" -ForegroundColor Cyan
        Expand-Archive -LiteralPath $tmp -DestinationPath $dest -Force
        Remove-Item -LiteralPath $tmp -Force
        $server = Get-ChildItem -LiteralPath $dest -Recurse -Filter 'rpfm_server.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $server) { throw "解压后没有 rpfm_server.exe：$dest" }
        Add-ConfigChange 'rpfm_server_exe' $server.FullName
        Write-Status 'RPFM 服务程序' $true $server.FullName
        Write-Host "提示：首次使用建议运行同目录的 rpfm_ui.exe，选择 ATTILA 并下载 schema。" -ForegroundColor Yellow
        return $server.FullName
    } catch {
        Write-Host ("RPFM 安装失败：{0}" -f $_.Exception.Message) -ForegroundColor Red
        Write-Host "可手动下载后在本脚本或工作台「设置」中填写路径。" -ForegroundColor Yellow
        return ''
    }
}

function Ensure-Blender {
    $candidate = Get-ConfigValue 'blender_path'
    if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
        Write-Status 'Blender（可选）' $true $candidate
        return $candidate
    }
    $found = Get-ChildItem -LiteralPath (Join-Path $Root 'data\tools') -Directory -Filter 'blender*' -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName 'blender.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
    if ($found) {
        Add-ConfigChange 'blender_path' $found
        Write-Status 'Blender（可选）' $true $found
        return $found
    }
    Write-Status 'Blender（可选）' $false '未找到'
    if ($CheckOnly) { return '' }
    if (-not (Confirm-Step "是否下载并解压 Blender $BlenderVersion 便携版（约 380 MB，仅单位卡最终渲染需要）")) {
        return ''
    }
    try {
        $name = "blender-$BlenderVersion-windows-x64.zip"
        $url = "https://download.blender.org/release/Blender4.5/$name"
        $tmp = Join-Path ([IO.Path]::GetTempPath()) $name
        Write-Host "下载 $name…" -ForegroundColor Yellow
        Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing -TimeoutSec 1800
        if ((Get-Item -LiteralPath $tmp).Length -lt 100MB) { throw "下载文件异常：$tmp" }
        $tools = Join-Path $Root 'data\tools'
        New-Item -ItemType Directory -Force -Path $tools | Out-Null
        Write-Host "解压 Blender…" -ForegroundColor Cyan
        Expand-Archive -LiteralPath $tmp -DestinationPath $tools -Force
        Remove-Item -LiteralPath $tmp -Force
        $exe = Get-ChildItem -LiteralPath $tools -Recurse -Filter 'blender.exe' -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "blender-$([regex]::Escape($BlenderVersion))" } |
            Select-Object -First 1
        if (-not $exe) { $exe = Get-ChildItem -LiteralPath $tools -Recurse -Filter 'blender.exe' -ErrorAction SilentlyContinue | Select-Object -First 1 }
        if (-not $exe) { throw "解压后没有 blender.exe：$tools" }
        Add-ConfigChange 'blender_path' $exe.FullName
        Write-Status 'Blender（可选）' $true $exe.FullName
        return $exe.FullName
    } catch {
        Write-Host ("Blender 安装失败：{0}" -f $_.Exception.Message) -ForegroundColor Red
        return ''
    }
}

function Find-Java {
    $candidates = New-Object System.Collections.Generic.List[string]
    $fromConfig = Get-ConfigValue 'java_exe'
    if ($fromConfig) { $candidates.Add($fromConfig) }
    if ($env:JAVA_HOME) { $candidates.Add((Join-Path $env:JAVA_HOME 'bin\java.exe')) }
    $cmd = Get-Command java -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    $workspaceTools = Join-Path (Split-Path -Parent $Root) 'tools'
    if (Test-Path -LiteralPath $workspaceTools) {
        Get-ChildItem -LiteralPath $workspaceTools -Directory -Filter 'jdk*' -ErrorAction SilentlyContinue |
            ForEach-Object { Join-Path $_.FullName 'bin\java.exe' } |
            ForEach-Object { $candidates.Add($_) }
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    return ''
}

function Ensure-Java {
    $java = Find-Java
    if ($java) {
        Add-ConfigChange 'java_exe' $java
        Write-Status 'Java（可选，UI 布局）' $true $java
        return $java
    }
    Write-Status 'Java（可选，UI 布局）' $false '未找到'
    if ($CheckOnly) { return '' }
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget -and (Confirm-Step "是否用 winget 安装 Microsoft OpenJDK 21（联网，UI 布局编辑可选）")) {
        & winget install -e --id Microsoft.OpenJDK.21 --accept-package-agreements --accept-source-agreements
        $java = Find-Java
        if (-not $java) {
            $java = Get-ChildItem -LiteralPath (Join-Path $env:ProgramFiles 'Microsoft') -Directory -Filter 'jdk-*' -ErrorAction SilentlyContinue |
                ForEach-Object { Join-Path $_.FullName 'bin\java.exe' } |
                Where-Object { Test-Path -LiteralPath $_ } |
                Select-Object -First 1
        }
        if ($java) {
            Add-ConfigChange 'java_exe' $java
            Write-Status 'Java（可选，UI 布局）' $true $java
            return $java
        }
        Write-Host "安装后仍未找到 java.exe；可在工作台「设置」中手动填写。" -ForegroundColor Yellow
    } else {
        Write-Host "未安装 Java 不影响大部分功能；需要 UI 布局编辑时再安装。" -ForegroundColor Yellow
    }
    return ''
}

function Test-TwuiplugDir {
    param([string]$Dir)
    if (-not $Dir) { return $false }
    return (
        (Test-Path -LiteralPath (Join-Path $Dir 'lib')) -and
        (Test-Path -LiteralPath (Join-Path $Dir 'work\etwng\ui\lib')) -and
        (Test-Path -LiteralPath (Join-Path $Dir 'work\etwng\ui\bin\ui2xml')) -and
        (Test-Path -LiteralPath (Join-Path $Dir 'work\gemsjruby')) -and
        (Test-Path -LiteralPath (Join-Path $Dir 'work\xml2ui_driver.rb'))
    )
}

function Ensure-Twuiplug {
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($TwuiplugDir) { $candidates.Add($TwuiplugDir) }
    $fromConfig = Get-ConfigValue 'twuiplug_dir'
    if ($fromConfig) { $candidates.Add($fromConfig) }
    if ($env:TWUIPLUG_DIR) { $candidates.Add($env:TWUIPLUG_DIR) }
    $candidates.Add((Join-Path (Split-Path -Parent $Root) 'tools\twuiplug'))
    $candidates.Add((Join-Path $Root 'data\tools\twuiplug'))
    foreach ($candidate in $candidates) {
        if (Test-TwuiplugDir $candidate) {
            $resolved = (Resolve-Path -LiteralPath $candidate).Path
            Add-ConfigChange 'twuiplug_dir' $resolved
            Write-Status 'twuiplug（可选，UI 布局）' $true $resolved
            return $resolved
        }
    }
    Write-Status 'twuiplug（可选，UI 布局）' $false '未找到'
    if (-not $CheckOnly) {
        Write-Host "twuiplug 需要 lib/jruby-complete-*.jar、work/etwng/ui 和 work/gemsjruby；可从 https://github.com/bukowa/twuiplug 获取后配置。" -ForegroundColor Yellow
    }
    return ''
}

Read-Config

Write-Host "Attila Data Workbench 安装与依赖检查" -ForegroundColor Green
Write-Host "工作台目录：$Root"
Write-Host "配置文件：$ConfigPath"
if ($CheckOnly) { Write-Host "模式：只检查，不联网、不安装、不写配置" -ForegroundColor Yellow }

Write-Section "1. 基础运行环境"
$python = Ensure-Python
$pythonPackages = Test-PythonPackages $python
if ($pythonPackages) {
    Write-Status 'Python 依赖' $true 'Pillow / numpy / openpyxl'
} else {
    Write-Status 'Python 依赖' $false '缺少 Pillow / numpy / openpyxl'
    if (-not $CheckOnly -and $python -and (Confirm-Step "是否安装 requirements.txt 中的 Python 依赖")) {
        $pythonPackages = Install-PythonPackages $python
        Write-Status 'Python 依赖' $pythonPackages ''
    }
}
$game = Ensure-GameRoot

Write-Section "2. 必需服务"
$rpfm = Ensure-Rpfm

Write-Section "3. 可选服务"
$blender = Ensure-Blender
$java = Ensure-Java
$twuiplug = Ensure-Twuiplug

Write-Section "4. 结果"
Save-Config
$requiredReady = [bool]($python -and $pythonPackages -and $game -and $rpfm)
Write-Host ("必需项：{0}" -f $(if ($requiredReady) { '就绪' } else { '未完成' })) -ForegroundColor $(if ($requiredReady) { 'Green' } else { 'Yellow' })
Write-Host "下一步："
Write-Host "  1. 运行 start.ps1 启动工作台。"
Write-Host "  2. 如首次使用 RPFM，先运行 rpfm_ui.exe 选择 ATTILA 并下载 schema。"
Write-Host "  3. 打开工作台「设置」确认路径，然后在「总览」导入数据快照。"
Write-Host "  4. 使用手册与语言切换说明见 docs/20-数据工作台使用手册与安装.md。"
if (-not $requiredReady) {
    Write-Host "请先补齐上面标为 [--] 的必需项。" -ForegroundColor Yellow
    exit 1
}
exit 0
