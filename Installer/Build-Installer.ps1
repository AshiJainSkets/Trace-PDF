# Builds Output\Skets Trace PDF Setup <version>.exe  (run:  powershell -ExecutionPolicy Bypass -File Build-Installer.ps1)
# Needs: internet (once, to fetch embeddable Python + packages), Python 3.12 on PATH (or the project .venv), Inno Setup 6.
# The finished setup is fully self-contained: it carries its own Python and every package, so end users need nothing pre-installed.
# 2.0.0 since 18 Dec 2026: the second tester release; same AppId as 1.0.0, so it updates an installed 1.0.0 in place
param([ValidatePattern("^\d+\.\d+\.\d+$")][string]$Version = "2.0.0")
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$root = Split-Path -Parent $here
$stage = Join-Path $here "build\app-v2"
$cache = Join-Path $here "cache"
$pyVer = "3.12.0"                      # must match the Python used to download packages below (cp312, 64-bit)
$embedZip = Join-Path $cache "python-$pyVer-embed-amd64.zip"

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isinfo.php" }
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
if ((& $py -c "import sys;print('%d.%d' % sys.version_info[:2])") -ne "3.12") { throw "Build needs Python 3.12 (packages must be cp312)." }

Write-Host "1/5 Clean staging folder"
if (Test-Path -LiteralPath $stage) {
    $expectedStage = [IO.Path]::GetFullPath((Join-Path $here "build\app-v2"))
    $resolvedStage = (Resolve-Path -LiteralPath $stage).ProviderPath
    $stageItem = Get-Item -LiteralPath $resolvedStage
    if ($resolvedStage -ne $expectedStage -or ($stageItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        ($stageItem.Parent.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected staging folder: $resolvedStage"
    }
    Remove-Item -LiteralPath $resolvedStage -Recurse -Force
}
New-Item -ItemType Directory -Force $stage, $cache | Out-Null

function Copy-StageFiles([string]$Source, [string]$Destination, [string[]]$Excluded) {
    robocopy $Source $Destination /E /XD $Excluded /NFL /NDL /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copy failed from $Source (robocopy $LASTEXITCODE)" }
}

Write-Host "2/5 App files"
Copy-StageFiles "$root\backend\app" "$stage\backend\app" @("__pycache__")
Copy-StageFiles "$root\desktop" "$stage\desktop" @("__pycache__")   # the native PySide6 app (no web frontend is shipped)
Copy-StageFiles "$root\docs" "$stage\docs" @("__pycache__")
Copy-Item "$root\launcher.py", "$root\README.md" $stage
Copy-Item "$here\TracePDF.ico" $stage   # window icon
Copy-Item "$here\TracePDF.ico" $stage  # window icon for the native app

Write-Host "3/5 Embeddable Python $pyVer"
if (-not (Test-Path $embedZip)) { Invoke-WebRequest "https://www.python.org/ftp/python/$pyVer/python-$pyVer-embed-amd64.zip" -OutFile $embedZip }
Expand-Archive $embedZip "$stage\python" -Force
# Embedded Python ignores PYTHONPATH, so the app and package folders are listed in its ._pth file.
Set-Content "$stage\python\python312._pth" -Encoding ascii -Value @("python312.zip", ".", "..\backend", "..\site-packages", "..")
# App-local copy of the Visual C++ runtime (needed by OpenCV/NumPy; allowed to be redistributed this way).
foreach ($d in "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll") { Copy-Item "$env:WINDIR\System32\$d" "$stage\python" -ErrorAction SilentlyContinue }

Write-Host "4/5 Python packages"
# Copied from the project's tested .venv (same versions that passed the tests; works behind SSL-inspecting proxies where pip cannot
# download). Test tools and pip itself are left out.
$sp = Join-Path $root ".venv\Lib\site-packages"
if (-not (Test-Path "$sp\fastapi")) { throw "Create the venv first: python -m venv .venv ; .venv\Scripts\pip install -r backend\requirements.txt" }
Copy-StageFiles $sp "$stage\site-packages" @("__pycache__", "pip", "pip-*", "setuptools", "setuptools-*", "pkg_resources", "_distutils_hack", "pytest", "pytest-*", "_pytest", "pluggy", "pluggy-*", "iniconfig", "iniconfig-*", "~*")


Write-Host "5/5 Compile installer"
& $iscc /Q "/DAppVersion=$Version" "/DStageDir=$stage" "$here\TracePDF.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "Done: $here\Output\Skets Trace PDF Setup $Version.exe"
