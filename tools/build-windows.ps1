param([string]$Python = "python")

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$name = "Quartermaster-Desktop"

Push-Location -LiteralPath $project
try {
    & $Python -c "from importlib.metadata import version; from PySide6 import QtWebEngineCore, QtWebEngineWidgets; assert version('PySide6-Addons') == version('PySide6-Essentials') == '6.8.3', 'Install requirements-windows-build.txt; Qt and bundled notices must match'"
    if ($LASTEXITCODE -ne 0) { throw "The Windows build requires matching QtWebEngine dependencies from requirements-windows-build.txt." }
    & $Python -m PyInstaller --noconfirm --onedir --windowed --noupx --name $name `
        --paths . --paths engine `
        --hidden-import PySide6.QtWebEngineCore --hidden-import PySide6.QtWebEngineWidgets `
        --hidden-import winrt.windows.devices.bluetooth --hidden-import winrt.windows.foundation `
        --hidden-import winrt.windows.foundation.collections --hidden-import winrt.windows.storage.streams `
        --icon "$project/qmdesk/assets/icon.png" `
        --add-data "$project/qmdesk/assets:qmdesk/assets" `
        --add-data "$project/engine/quartermaster/assets:quartermaster/assets" `
        --add-data "$project/engine/VERSION:engine" `
        --add-data "$project/LICENSE:." --add-data "$project/engine/LICENSE:engine" `
        --add-data "$project/packaging/notices:notices" `
        --specpath build bin/quartermaster-desktop.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)." }

    $exe = Join-Path $project "dist/$name/$name.exe"
    $check = Start-Process -FilePath $exe -ArgumentList "--check" -WorkingDirectory (Split-Path -Parent $exe) `
        -WindowStyle Hidden -Wait -PassThru
    if ($check.ExitCode -ne 0) { throw "The Windows package failed its startup check ($($check.ExitCode))." }

    $package = Join-Path $project "dist/$name"
    Copy-Item -LiteralPath "$project/packaging/WINDOWS-SETUP.md" -Destination "$package/START-HERE.md"
    & $Python tools/write-runtime-info.py "$package/RUNTIME-VERSIONS.json"
    if ($LASTEXITCODE -ne 0) { throw "The package runtime inventory could not be generated." }
    foreach ($guide in @('START-HERE.md', 'RUNTIME-VERSIONS.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $package $guide) -PathType Leaf)) {
            throw "The Windows package is missing $guide."
        }
    }
    foreach ($required in @('QtWebEngineProcess.exe', 'qtwebengine_resources.pak', 'icudtl.dat', 'QtWebEngine-6.8.3-notices.zip')) {
        if (-not (Get-ChildItem -LiteralPath $package -Recurse -File -Filter $required)) {
            throw "The Windows package is missing $required."
        }
    }
    & $Python tools/check-maplibre-package.py $exe `
        --report "$project/build/maplibre-package-check.json" --log "$project/build/maplibre-package-check.log"
    if ($LASTEXITCODE -ne 0) { throw "The packaged MapLibre renderer failed; see build/maplibre-package-check.json and .log." }

    & $Python -m zipfile -c "dist/$name-Windows-x64.zip" "dist/$name"
    if ($LASTEXITCODE -ne 0) { throw "ZIP creation failed ($LASTEXITCODE)." }
    Get-Item -LiteralPath "dist/$name-Windows-x64.zip"
}
finally {
    Pop-Location
}
