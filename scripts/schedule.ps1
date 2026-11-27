# Register (or remove) the Windows scheduled tasks that run replay-buffer in WSL:
#   "replay-buffer ingest"     scripts/ingest.sh: a watcher that imports new hands within ~5 s;
#                              started every 15 minutes (a no-op while it's running)
#   "replay-buffer dashboard"  scripts/gui.sh at logon (-Gui), serving http://localhost:8501
#
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1                # ingest: register / update
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Remove        # ingest: unregister
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Gui [-Remove] # same for the dashboard
#
# Run it from the repo inside WSL (e.g. \\wsl.localhost\<distro>\...\scripts\schedule.ps1);
# the distro and the script's Linux path are worked out from where this file lives.
# Runs as you, only while you're logged in (the client only writes then anyway).
# conhost --headless keeps a console window from flashing up every 15 minutes.
# Output goes to ingest.log / gui.log in ~/.local/share/replay-buffer; imports are also in the
# ingest_log table.

param(
    [switch]$Remove,
    [switch]$Gui,           # the dashboard task instead of the ingest task
    [string]$Distro = "",   # default: the distro this script lives in, else WSL's default
    [string]$Script = "",   # default: ingest.sh / gui.sh next to this file, as a Linux path
    [int]$Minutes = 15
)

$name = if ($Gui) { "replay-buffer dashboard" } else { "replay-buffer ingest" }

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Removed '$name'."
    return
}

$here = Join-Path $PSScriptRoot $(if ($Gui) { "gui.sh" } else { "ingest.sh" })
if ($here -match '^\\\\wsl(?:\.localhost|\$)\\([^\\]+)(\\.*)$') {
    if (-not $Distro) { $Distro = $Matches[1] }
    if (-not $Script) { $Script = $Matches[2] -replace '\\', '/' }
} elseif (-not $Script) {
    # Script on a Windows drive: let WSL translate the path.
    $Script = (& wsl.exe wslpath -a ($here -replace '\\', '/')).Trim()
}
if (-not $Script) { throw "Could not work out the Linux path of $(Split-Path -Leaf $here); pass -Script." }

$wslArgs = if ($Distro) { "-d $Distro -e $Script" } else { "-e $Script" }
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe $wslArgs"
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
if ($Gui) {
    # Runs until logoff: no time limit, and restart it if it falls over.
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    $what = "Serve the replay-buffer dashboard at http://localhost:8501"
    $when = "at logon"
} else {
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
        -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
    # The watcher runs until logoff; the repeating trigger restarts it if it ever stops.
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $what = "Watch PokerStars on FanDuel hand histories and load new hands into SQLite (replay-buffer)"
    $when = "started every $Minutes min, watching continuously"
}

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description $what -Force | Out-Null
Write-Host "Registered '$name': $when -> wsl.exe $wslArgs"
