# Installs dependencies and starts CodeLens Studio.
#   .\start.ps1        build the frontend and serve everything on one port
#   .\start.ps1 -Dev   run the backend and the Vite dev server with hot reload
param(
    [switch]$Dev,
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$backend = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'

foreach ($tool in 'uv', 'npm.cmd') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Host "$tool was not found. See README.md for the required tools." -ForegroundColor Red
        exit 1
    }
}

function Invoke-In([string]$Directory, [string]$Command, [string[]]$Arguments) {
    Push-Location $Directory
    try { & $Command @Arguments } finally { Pop-Location }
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
    $arguments = @('run', 'python', '-m', 'codelens', '--port', $Port)
    if ($NoBrowser) { $arguments += '--no-browser' }
    Invoke-In $backend 'uv' $arguments
    exit 0
}

# The Vite proxy forwards /api to this fixed port.
$service = Start-Process 'uv' -WorkingDirectory $backend -NoNewWindow -PassThru -ArgumentList @(
    'run', 'uvicorn', 'codelens.api:create_app', '--factory', '--reload', '--reload-dir', 'codelens', '--port', '8765'
)
try {
    $vite = @('run', 'dev')
    if (-not $NoBrowser) { $vite += @('--', '--open') }
    Invoke-In $frontend 'npm.cmd' $vite
}
finally {
    if (-not $service.HasExited) { taskkill.exe /PID $service.Id /T /F | Out-Null }
}
