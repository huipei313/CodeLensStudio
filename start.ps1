# Installs dependencies and starts CodeLens Studio.
#   .\start.ps1             open the application; closing its window ends it
#   .\start.ps1 -Dev        run the backend and the Vite dev server with hot reload
#   .\start.ps1 -Lan        require CODELENS_ACCESS_TOKEN and listen on all IPv4 interfaces
#   .\start.ps1 -Shortcut   create a desktop shortcut that starts without a console
param(
    [switch]$Dev,
    [ValidateRange(1, 65535)][int]$Port,
    [switch]$NoBrowser,
    [switch]$KeepRunning,
    [switch]$Lan,
    [switch]$Rebuild,
    [switch]$Shortcut,
    [string]$ShortcutFolder = [Environment]::GetFolderPath('Desktop')
)

$ErrorActionPreference = 'Stop'
if ($Dev -and $Lan) { throw 'LAN access is only available in single-port mode.' }
if ($Lan -and -not $env:CODELENS_ACCESS_TOKEN) {
    throw 'Set CODELENS_ACCESS_TOKEN to a random token of at least 32 characters before using -Lan.'
}
$backend = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'

function Test-Running {
    $number = $Port
    if (-not $number) {
        # The application takes the next free port when another program uses the usual one.
        $number = 8765
        $folder = if ($env:CODELENS_HOME) { $env:CODELENS_HOME } else { Join-Path $HOME '.codelens-studio' }
        $record = Join-Path $folder 'service.json'
        try { if (Test-Path $record) { $number = [int](Get-Content $record -Raw | ConvertFrom-Json).port } } catch { }
    }
    $client = New-Object System.Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $number) } catch { return $false } finally { $client.Dispose() }
    try {
        $reply = Invoke-WebRequest "http://127.0.0.1:$number/api/session" -UseBasicParsing -TimeoutSec 3
        return $reply.Headers['X-App'] -eq 'codelens-studio'
    }
    catch { return $false }
}

# True when a source file is newer than the last build.
function Test-Outdated {
    $built = Get-Item (Join-Path $frontend 'dist\index.html') -ErrorAction SilentlyContinue
    if (-not $built) { return $true }
    $sources = @(Get-ChildItem (Join-Path $frontend 'src') -Recurse -File)
    $sources += Get-ChildItem $frontend -File
    $sources += @(Get-ChildItem (Join-Path $frontend 'public') -Recurse -File -ErrorAction SilentlyContinue)
    $newer = $sources | Where-Object { $_.LastWriteTimeUtc -gt $built.LastWriteTimeUtc }
    return [bool]$newer
}

function Invoke-In([string]$Directory, [string]$Command, [string[]]$Arguments) {
    $accessToken = $env:CODELENS_ACCESS_TOKEN
    $aiKey = $env:CODELENS_AI_API_KEY
    Push-Location $Directory
    try {
        if ($Command -eq 'npm.cmd' -or $Arguments[0] -eq 'sync') {
            $env:CODELENS_ACCESS_TOKEN = $null
            $env:CODELENS_AI_API_KEY = $null
        }
        & $Command @Arguments
    }
    finally {
        $env:CODELENS_ACCESS_TOKEN = $accessToken
        $env:CODELENS_AI_API_KEY = $aiKey
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$launch = @('run', '--locked', '--no-sync', 'python', '-m', 'codelens')
if ($Port) { $launch += @('--port', $Port) }
if ($Lan) { $launch += @('--host', '0.0.0.0') }
if ($NoBrowser) { $launch += '--no-browser' }
if ($KeepRunning) { $launch += '--keep-running' }

# Rebuilding under a running service would replace files its window still needs.
if (-not $Dev -and -not $Shortcut -and -not $Rebuild -and (Test-Running) `
    -and (Get-Command 'uv' -ErrorAction SilentlyContinue) `
    -and (Test-Path (Join-Path $backend '.venv\Scripts\python.exe'))) {
    Invoke-In $backend 'uv' $launch
    exit 0
}

foreach ($tool in 'uv', 'npm.cmd') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Host "$tool was not found. See README.md for the required tools." -ForegroundColor Red
        exit 1
    }
}

Invoke-In $backend 'uv' @('sync', '--locked', '--inexact')

$lock = Get-Item (Join-Path $frontend 'package-lock.json')
$installed = Get-Item (Join-Path $frontend 'node_modules\.package-lock.json') -ErrorAction SilentlyContinue
if (-not $installed -or $installed.LastWriteTime -lt $lock.LastWriteTime) {
    Invoke-In $frontend 'npm.cmd' @('ci')
}

if (-not $Dev) {
    if ($Rebuild -or (Test-Outdated)) { Invoke-In $frontend 'npm.cmd' @('run', 'build') }
    if ($Shortcut) {
        $path = Join-Path $ShortcutFolder 'CodeLens Studio.lnk'
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
        $link.TargetPath = Join-Path $backend '.venv\Scripts\pythonw.exe'
        $link.Arguments = '-m codelens' + $(if ($Port) { " --port $Port" })
        $link.WorkingDirectory = $backend
        $link.IconLocation = Join-Path $backend 'codelens\icon.ico'
        $link.Save()
        Write-Host "Created $path"
        exit 0
    }
    Invoke-In $backend 'uv' $launch
    exit 0
}

# The Vite proxy forwards /api to this fixed port.
$service = Start-Process 'uv' -WorkingDirectory $backend -NoNewWindow -PassThru -ArgumentList @(
    'run', '--locked', 'uvicorn', 'codelens.api:create_app', '--factory', '--reload', '--reload-dir', 'codelens',
    '--host', '127.0.0.1', '--port', '8765', '--no-proxy-headers', '--no-access-log'
)
try {
    $vite = @('run', 'dev')
    if (-not $NoBrowser) { $vite += @('--', '--open') }
    Invoke-In $frontend 'npm.cmd' $vite
}
finally {
    if (-not $service.HasExited) { taskkill.exe /PID $service.Id /T /F | Out-Null }
}
