# Builds the Windows program into dist\:
#   CodeLensStudio-Setup-<version>.exe      installer for the current user
#   CodeLensStudio-<version>-portable.zip   the same program without an installer
#   .\packaging\build.ps1               full build
#   .\packaging\build.ps1 -SkipFrontend reuse frontend\dist
param([switch]$SkipFrontend)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$work = Join-Path $root 'build'
$dist = Join-Path $root 'dist'
$source = Join-Path $PSScriptRoot 'installer'

function Invoke-Tool([string]$Command, [string[]]$Arguments) {
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) {
        throw "$Command was not found."
    }
    $accessToken = $env:CODELENS_ACCESS_TOKEN
    $aiKey = $env:CODELENS_AI_API_KEY
    # Tools report progress on stderr, which PowerShell 5.1 would treat as a failure when redirected.
    $ErrorActionPreference = 'Continue'
    try {
        $env:CODELENS_ACCESS_TOKEN = $null
        $env:CODELENS_AI_API_KEY = $null
        & $Command @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Command failed with exit code $LASTEXITCODE." }
    }
    finally {
        $env:CODELENS_ACCESS_TOKEN = $accessToken
        $env:CODELENS_AI_API_KEY = $aiKey
    }
}

$versionLine = Get-Content (Join-Path $backend 'codelens\__init__.py') | Select-String '__version__ = "(\d+\.\d+\.\d+)"'
$version = $versionLine.Matches[0].Groups[1].Value
Write-Host "CodeLens Studio $version"

$commit = ''
$ErrorActionPreference = 'Continue'
$gitOut = & git -C $root rev-parse HEAD 2>$null
if ($LASTEXITCODE -eq 0 -and $gitOut) { $commit = "$gitOut".Trim() }
$ErrorActionPreference = 'Stop'
$builtAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

Invoke-Tool 'uv' @('sync', '--project', $backend, '--locked', '--group', 'build')
if (-not $SkipFrontend) {
    Invoke-Tool 'npm.cmd' @('--prefix', $frontend, 'ci')
    Invoke-Tool 'npm.cmd' @('--prefix', $frontend, 'run', 'build')
}
foreach ($folder in $work, $dist) { New-Item -ItemType Directory -Force $folder | Out-Null }

$buildMeta = @{ version = $version; commit = $commit; built_at = $builtAt } | ConvertTo-Json -Compress
[IO.File]::WriteAllText((Join-Path $work 'build.json'), $buildMeta, $utf8NoBom)

$python = Join-Path $backend '.venv\Scripts\python.exe'
Invoke-Tool $python @(
    '-m', 'PyInstaller', '--noconfirm', '--clean', '--log-level', 'WARN',
    '--distpath', (Join-Path $work 'app'), '--workpath', (Join-Path $work 'pyinstaller'),
    (Join-Path $PSScriptRoot 'codelens.spec')
)
$app = Join-Path $work 'app\CodeLensStudio'

Add-Type -AssemblyName System.IO.Compression.FileSystem
function New-Zip([string]$Folder, [string]$Target, [bool]$WithFolder) {
    Remove-Item $Target -ErrorAction SilentlyContinue
    $level = [IO.Compression.CompressionLevel]::Optimal
    [IO.Compression.ZipFile]::CreateFromDirectory($Folder, $Target, $level, $WithFolder)
}
New-Zip $app (Join-Path $dist "CodeLensStudio-$version-portable.zip") $true

# The C# compiler is part of the .NET Framework, which every supported Windows has.
$csc = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$build = Join-Path $work 'Build.cs'
Set-Content $build "static class Build { public const string Version = `"$version`"; }" -Encoding ASCII
$options = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', '/warnaserror+',
    '/reference:System.dll', '/reference:System.Core.dll', '/reference:Microsoft.CSharp.dll',
    '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll',
    '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
    "/win32icon:$(Join-Path $backend 'codelens\icon.ico')", "/win32manifest:$(Join-Path $source 'app.manifest')"
)
$shared = @((Join-Path $source 'Common.cs'), $build)
Invoke-Tool $csc ($options + "/out:$(Join-Path $app 'Uninstall.exe')" + (Join-Path $source 'Uninstall.cs') + $shared)
$payload = Join-Path $work 'payload.zip'
New-Zip $app $payload $false
$setup = Join-Path $dist "CodeLensStudio-Setup-$version.exe"
Invoke-Tool $csc ($options + "/resource:$payload,payload.zip" + "/out:$setup" + (Join-Path $source 'Setup.cs') + $shared)
Remove-Item (Join-Path $app 'Uninstall.exe'), $payload

$portableName = "CodeLensStudio-$version-portable.zip"
$setupName = "CodeLensStudio-Setup-$version.exe"
$portableItem = Get-Item (Join-Path $dist $portableName)
$setupItem = Get-Item (Join-Path $dist $setupName)
$portableHash = (Get-FileHash $portableItem.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
$setupHash = (Get-FileHash $setupItem.FullName -Algorithm SHA256).Hash.ToLowerInvariant()

$sums = @(
    "$setupHash  $setupName",
    "$portableHash  $portableName"
) -join "`n"
[IO.File]::WriteAllText((Join-Path $dist 'SHA256SUMS.txt'), "$sums`n", $utf8NoBom)

$updateMeta = [ordered]@{
    version = $version
    commit = $commit
    published_at = $builtAt
    setup_name = $setupName
    setup_size = $setupItem.Length
    setup_sha256 = $setupHash
    portable_name = $portableName
    portable_size = $portableItem.Length
    portable_sha256 = $portableHash
} | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $dist 'update.json'), "$updateMeta`n", $utf8NoBom)

Get-ChildItem $dist -File -Filter "*$version*" | ForEach-Object {
    '{0}  {1:N1} MB  SHA256 {2}' -f $_.Name, ($_.Length / 1MB), (Get-FileHash $_.FullName).Hash
}
