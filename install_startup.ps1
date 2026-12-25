# Starts the JARVIS app at sign-in, minimised in the taskbar.
#   .\install_startup.ps1          set it up
#   .\install_startup.ps1 -Remove  undo it
#
# A scheduled task, not the Startup folder: Windows works through that folder last and one program at a
# time, which left him waiting three minutes after sign-in.
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'JARVIS'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host 'JARVIS no longer starts with Windows.'
    return
}

$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\wscript.exe" -Argument ('"' + (Join-Path $PSScriptRoot 'start_alfred.vbs') + '"') -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $me
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
# Priority 4 is normal; tasks otherwise run with low CPU and disk priority, which would slow him down
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 4
Register-ScheduledTask -TaskName $name -Description 'Starts the JARVIS app at sign-in' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null

# The old way of starting him, so that he isn't started a second time minutes later
foreach ($old in 'Alfred.lnk', 'Alfred Protocol.lnk') {
    $path = Join-Path ([Environment]::GetFolderPath('Startup')) $old
    if ((Test-Path $path) -and ((New-Object -ComObject WScript.Shell).CreateShortcut($path) | ForEach-Object { "$($_.TargetPath) $($_.Arguments)" }) -like "*$PSScriptRoot*start_alfred*") {
        Remove-Item $path
        Write-Host "Replaced the old startup shortcut ($old)."
    }
}
Write-Host 'JARVIS will start as soon as you sign in.'
