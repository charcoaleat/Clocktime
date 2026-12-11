[CmdletBinding()]
param(
    [string]$Python = 'python',
    [string]$InnoCompiler
)

$ErrorActionPreference = 'Stop'

if (-not $InnoCompiler) {
    $command = Get-Command 'ISCC.exe' -ErrorAction SilentlyContinue
    if ($command) {
        $InnoCompiler = $command.Source
    } else {
        $InnoCompiler = @((Join-Path $env:LOCALAPPDATA 'Programs'), ${env:ProgramFiles(x86)}, $env:ProgramFiles) |
            Where-Object { $_ } |
            ForEach-Object { Join-Path $_ 'Inno Setup 6\ISCC.exe' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
            Select-Object -First 1
    }
}
if (-not $InnoCompiler -or -not (Test-Path -LiteralPath $InnoCompiler -PathType Leaf)) {
    throw 'Install Inno Setup 6.7.4 or pass the full path to ISCC.exe with -InnoCompiler.'
}
$InnoCompiler = (Resolve-Path -LiteralPath $InnoCompiler).Path
$Python = (Get-Command $Python -CommandType Application).Source

Push-Location $PSScriptRoot
try {
    $version = (Get-Content -LiteralPath 'VERSION' -Raw).Trim()
    if ($version -notmatch '^(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})$' -or
        ($version.Split('.') | Where-Object { [int]$_ -gt 65535 })) {
        throw 'VERSION must contain major.minor.patch, with each number in the range 0-65535.'
    }

    & $Python -c "import platform, sys; sys.exit(not (sys.platform == 'win32' and platform.machine() == 'AMD64' and sys.maxsize > 2**32 and sys.version_info[:2] == (3, 11)))"
    if ($LASTEXITCODE -ne 0) { throw 'Use Python 3.11 x64 for Windows.' }

    & $Python -m py_compile focus-rest-desktop.py activity_dashboard.py activity_analytics.py cycle_planner.py localization.py ui_theme.py
    if ($LASTEXITCODE -ne 0) { throw 'Python syntax check failed.' }

    # Keep each version's build tree separate so an open installed/portable
    # executable from the prior build cannot block PyInstaller's clean pass.
    $buildRoot = Join-Path $PSScriptRoot "build\release-$version"
    $outputRoot = Join-Path $PSScriptRoot 'outputs\release'
    New-Item -ItemType Directory -Force -Path $buildRoot, $outputRoot | Out-Null
    $iconPath = Join-Path $buildRoot 'Clocktime.ico'
    & $Python -c 'from PIL import Image; import sys; Image.open(sys.argv[1]).save(sys.argv[2], sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])' 'assets/icons/png/clocktime-app.png' $iconPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Windows icon.' }

    $resourceVersion = ($version.Split('.') + '0') -join ', '
    $versionInfo = Join-Path $buildRoot 'version-info.txt'
    @"
VSVersionInfo(
    ffi=FixedFileInfo(filevers=($resourceVersion), prodvers=($resourceVersion),
                      mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('CompanyName', 'charcoaleat'),
        StringStruct('FileDescription', 'Clocktime'),
        StringStruct('FileVersion', '$version.0'),
        StringStruct('InternalName', 'Clocktime'),
        StringStruct('OriginalFilename', 'Clocktime.exe'),
        StringStruct('ProductName', 'Clocktime'),
        StringStruct('ProductVersion', '$version')
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | Set-Content -LiteralPath $versionInfo -Encoding Ascii

    $appDist = Join-Path $buildRoot 'dist'
    $pythonBaseDir = & $Python -c 'import sys; print(sys.base_prefix)'
    $buildArgs = @(
        '--clean', '--noconfirm', '--onedir', '--noconsole', '--noupx',
        '--name', 'Clocktime', '--distpath', $appDist,
        '--workpath', (Join-Path $buildRoot 'work'), '--specpath', $buildRoot,
        '--version-file', $versionInfo, '--icon', $iconPath, '--paths', '.',
        '--additional-hooks-dir', (Join-Path $PSScriptRoot 'installer\pyinstaller-hooks'),
        '--hidden-import', 'activity_dashboard', '--hidden-import', 'activity_analytics',
        '--hidden-import', 'cycle_planner',
        '--copy-metadata', 'Pillow', '--copy-metadata', 'pystray',
        '--copy-metadata', 'six', '--copy-metadata', 'PyInstaller',
        '--add-data', "$PSScriptRoot\assets\icons\png;icons",
        '--add-data', "$PSScriptRoot\assets\sounds;sounds",
        '--add-data', "$pythonBaseDir\LICENSE.txt;licenses\Python",
        'focus-rest-desktop.py'
    )
    & $Python -m PyInstaller @buildArgs
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller could not package Clocktime.' }

    $appDir = Join-Path $appDist 'Clocktime'
    & $InnoCompiler '/Qp' "/DReleaseVersion=$version" "/DBundleDir=$appDir" "/DReleaseIcon=$iconPath" "/O$outputRoot" 'installer\Clocktime.iss'
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup could not build the installer.' }

    $installer = Get-Item -LiteralPath (Join-Path $outputRoot "Clocktime-Setup-$version-x64.exe")
    $hash = Get-FileHash -LiteralPath $installer.FullName -Algorithm SHA256
    [pscustomobject]@{ Path = $installer.FullName; Bytes = $installer.Length; SHA256 = $hash.Hash }
} finally {
    Pop-Location
}
