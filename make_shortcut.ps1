# Creates the "Gesture Control" shortcut on the desktop.
# Run it via make_shortcut.bat (double-click).
$app = $PSScriptRoot
$pythonw = Join-Path $app '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) {
    Write-Host 'The environment is not installed yet. Run run.bat once, then run this file again.'
    exit 1
}
$desktop = [Environment]::GetFolderPath('Desktop')
$icon = (Join-Path $app 'assets\icon.ico') + ',0'
$shell = New-Object -ComObject WScript.Shell

function New-AppShortcut($name, $script, $description) {
    $lnkPath = Join-Path $desktop ($name + '.lnk')
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '"' + (Join-Path $app $script) + '"'
    $lnk.WorkingDirectory = $app
    $lnk.IconLocation = $icon
    $lnk.Description = $description
    $lnk.Save()
    Write-Host "Shortcut created: $lnkPath"
}

New-AppShortcut 'Gesture Control' 'launcher.pyw' 'Gesture Control: control the PC with hand gestures'
New-AppShortcut 'Gesture Control Settings' 'settings_gui.pyw' 'Gesture Control: choose what each gesture does'
