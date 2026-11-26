# Register (or remove) the Windows scheduled task that runs scripts/ingest.sh in WSL every 15 minutes.
#
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1            # register / update
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Remove    # unregister
#
# Run it from the repo inside WSL (e.g. \\wsl.localhost\<distro>\...\scripts\schedule.ps1);
# the distro and the script's Linux path are worked out from where this file lives.
# Runs as you, only while you're logged in (the client only writes then anyway).
# conhost --headless keeps a console window from flashing up every 15 minutes.
# Output goes to ~/.local/share/replay-buffer/ingest.log; runs are also in the ingest_log table.

param(
    [switch]$Remove,
    [string]$Distro = "",   # default: the distro this script lives in, else WSL's default
    [string]$Script = "",   # default: ingest.sh next to this file, as a Linux path
    [int]$Minutes = 15
)

$name = "replay-buffer ingest"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Removed '$name'."
    return
}

$here = Join-Path $PSScriptRoot "ingest.sh"
if ($here -match '^\\\\wsl(?:\.localhost|\$)\\([^\\]+)(\\.*)$') {
    if (-not $Distro) { $Distro = $Matches[1] }
    if (-not $Script) { $Script = $Matches[2] -replace '\\', '/' }
} elseif (-not $Script) {
    # Script on a Windows drive: let WSL translate the path.
    $Script = (& wsl.exe wslpath -a ($here -replace '\\', '/')).Trim()
}
if (-not $Script) { throw "Could not work out the Linux path of ingest.sh; pass -Script." }

$wslArgs = if ($Distro) { "-d $Distro -e $Script" } else { "-e $Script" }
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe $wslArgs"
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Load new PokerStars on FanDuel hand histories into SQLite (replay-buffer)" `
    -Force | Out-Null
Write-Host "Registered '$name': every $Minutes min -> wsl.exe $wslArgs"
