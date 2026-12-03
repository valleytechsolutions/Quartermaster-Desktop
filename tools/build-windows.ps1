param([string]$Python = "python")

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$name = "Quartermaster-Desktop"

Push-Location -LiteralPath $project
try {
    & $Python -m PyInstaller --noconfirm --onedir --windowed --noupx --name $name `
        --paths . --paths engine `
        --hidden-import winrt.windows.devices.bluetooth --hidden-import winrt.windows.foundation `
        --hidden-import winrt.windows.foundation.collections --hidden-import winrt.windows.storage.streams `
        --icon "$project/qmdesk/assets/icon.png" `
        --add-data "$project/qmdesk/assets:qmdesk/assets" `
        --add-data "$project/engine/quartermaster/assets:quartermaster/assets" `
        --add-data "$project/engine/VERSION:engine" `
        --add-data "$project/LICENSE:." --add-data "$project/engine/LICENSE:engine" `
        --specpath build bin/quartermaster-desktop.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)." }

    $exe = Join-Path $project "dist/$name/$name.exe"
    $check = Start-Process -FilePath $exe -ArgumentList "--check" -WorkingDirectory (Split-Path -Parent $exe) `
        -WindowStyle Hidden -Wait -PassThru
    if ($check.ExitCode -ne 0) { throw "The Windows package failed its startup check ($($check.ExitCode))." }

    & $Python -m zipfile -c "dist/$name-Windows-x64.zip" "dist/$name"
    if ($LASTEXITCODE -ne 0) { throw "ZIP creation failed ($LASTEXITCODE)." }
    Get-Item -LiteralPath "dist/$name-Windows-x64.zip"
}
finally {
    Pop-Location
}
