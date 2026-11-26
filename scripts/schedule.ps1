# Register (or remove) the Windows scheduled task that runs scripts/ingest.sh in WSL every 15 minutes.
#
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1            # register / update
#   powershell.exe -ExecutionPolicy Bypass -File scripts\schedule.ps1 -Remove    # unregister
#
# Runs as you, only while you're logged in (the client only writes then anyway).
# conhost --headless keeps a console window from flashing up every 15 minutes.
# Output goes to data/ingest.log in the repo; each run is also in the ingest_log table.

param(
    [switch]$Remove,
    [string]$Distro = "Ubuntu",
    [string]$Script = "/home/jason/dev/replay-buffer/scripts/ingest.sh",
    [int]$Minutes = 15
)

$name = "replay-buffer ingest"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Removed '$name'."
    return
}

$action = New-ScheduledTaskAction -Execute "conhost.exe" `
    -Argument "--headless wsl.exe -d $Distro -e $Script"
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Load new PokerStars on FanDuel hand histories into SQLite (replay-buffer)" `
    -Force | Out-Null
Write-Host "Registered '$name': every $Minutes min -> wsl $Distro $Script"
