# Creates the "Gesture Control" shortcut on the desktop.
# Run it via make_shortcut.bat (double-click).
$app = $PSScriptRoot
$pythonw = Join-Path $app '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) {
    Write-Host 'The environment is not installed yet. Run run.bat once, then run this file again.'
    exit 1
}
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'Gesture Control.lnk'
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = '"' + (Join-Path $app 'launcher.pyw') + '"'
$lnk.WorkingDirectory = $app
$lnk.IconLocation = (Join-Path $app 'assets\icon.ico') + ',0'
$lnk.Description = 'Gesture Control: control the PC with hand gestures'
$lnk.Save()
Write-Host "Shortcut created: $lnkPath"
