param(
    [string]$TargetPython,
    [string]$WorkDir,
    [string]$Icon,
    [string]$ShortcutDir,
    [string]$Name = "MCAgentX"
)
$wsh = New-Object -ComObject WScript.Shell
$lnk = $wsh.CreateShortcut((Join-Path $ShortcutDir "$Name.lnk"))
$lnk.TargetPath = $TargetPython
$lnk.Arguments = "-m shell.window"
$lnk.WorkingDirectory = $WorkDir
$lnk.IconLocation = if ($Icon) { "$Icon,0" } else { "$TargetPython,0" }
$lnk.Description = "MCAgentX - Minecraft AI Agent 平台"
$lnk.Save()
