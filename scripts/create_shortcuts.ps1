# Creates the "Maullas Pechka" and "Maullas Pechka Stop" shortcuts with the project icon.
# Run again after moving the project folder (shortcuts store absolute paths).
#   powershell -ExecutionPolicy Bypass -File scripts\create_shortcuts.ps1
# Comments are in English on purpose: Windows PowerShell 5.1 misreads UTF-8 without BOM.
$root  = Split-Path -Parent $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell

foreach ($item in @(@('Maullas Pechka', 'start.bat'), @('Maullas Pechka Stop', 'stop.bat'))) {
    $link = $shell.CreateShortcut((Join-Path $root "$($item[0]).lnk"))
    $link.TargetPath       = Join-Path $root $item[1]
    $link.WorkingDirectory = $root
    $link.IconLocation     = (Join-Path $root 'web\favicon.ico') + ',0'
    $link.WindowStyle      = 7      # minimized
    $link.Save()
    Write-Output "Shortcut created: $($item[0]).lnk"
}
