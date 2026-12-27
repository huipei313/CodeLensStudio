# Installs dependencies and starts CodeLens Studio.
#   .\start.ps1        build the frontend and serve everything on one port
#   .\start.ps1 -Dev   run the backend and the Vite dev server with hot reload
#   .\start.ps1 -Lan   require CODELENS_ACCESS_TOKEN and listen on all IPv4 interfaces
param(
    [switch]$Dev,
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$Lan
)

$ErrorActionPreference = 'Stop'
if ($Dev -and $Lan) { throw 'LAN access is only available in single-port mode.' }
if ($Lan -and -not $env:CODELENS_ACCESS_TOKEN) {
    throw 'Set CODELENS_ACCESS_TOKEN to a random token of at least 32 characters before using -Lan.'
}
$backend = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'

foreach ($tool in 'uv', 'npm.cmd') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Host "$tool was not found. See README.md for the required tools." -ForegroundColor Red
        exit 1
    }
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

Invoke-In $backend 'uv' @('sync', '--locked')

$lock = Get-Item (Join-Path $frontend 'package-lock.json')
$installed = Get-Item (Join-Path $frontend 'node_modules\.package-lock.json') -ErrorAction SilentlyContinue
if (-not $installed -or $installed.LastWriteTime -lt $lock.LastWriteTime) {
    Invoke-In $frontend 'npm.cmd' @('ci')
}

if (-not $Dev) {
    Invoke-In $frontend 'npm.cmd' @('run', 'build')
    $arguments = @('run', '--locked', 'python', '-m', 'codelens', '--port', $Port)
    if ($Lan) { $arguments += @('--host', '0.0.0.0') }
    if ($NoBrowser) { $arguments += '--no-browser' }
    Invoke-In $backend 'uv' $arguments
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
