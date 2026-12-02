# Opt-in logon task for an already initialized ComputerPilot workspace.
[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [ValidateSet('Status','Install','Remove')]
    [string]$Action = 'Status',
    [ValidatePattern('^[a-zA-Z0-9 ._-]{1,128}$')]
    [string]$RequireAdapter
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$owner = $identity.Name
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $data = [Text.Encoding]::UTF8.GetBytes($root.ToUpperInvariant() + '|' + $identity.User.Value)
    $hash = [BitConverter]::ToString($sha.ComputeHash($data)).Replace('-', '').Substring(0, 12)
} finally {
    $sha.Dispose()
}
$taskName = 'ComputerPilot-BootRecovery-' + $hash
$argsText = '-m scripts.boot_recovery'
if ($RequireAdapter) {
    $argsText += ' --require-adapter "' + $RequireAdapter + '"'
}
$existing = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($existing) {
    $actions = @($existing.Actions)
    if ($actions.Count -ne 1 -or $actions[0].Execute -ne $pythonw -or
        $actions[0].WorkingDirectory -ne $root -or
        $actions[0].Arguments -notmatch '^-m scripts\.boot_recovery(?: --require-adapter "[a-zA-Z0-9 ._-]{1,128}")?$') {
        throw 'A task with this name exists but does not belong to this launcher. Refusing to modify it.'
    }
}
if ($Action -eq 'Status') {
    [pscustomobject]@{
        TaskName = $taskName
        Installed = [bool]$existing
        State = if ($existing) { [string]$existing.State } else { 'NotInstalled' }
        AdapterGate = if ($existing) { [string]$existing.Actions[0].Arguments } else { $null }
    }
    return
}
if ($Action -eq 'Remove') {
    if ($existing) {
        if ($existing.State -eq 'Running') {
            throw 'Stop the running Supervisor using its panel before removing boot recovery.'
        }
        if ($PSCmdlet.ShouldProcess($taskName, 'Unregister boot recovery')) {
            Unregister-ScheduledTask -TaskName $taskName -TaskPath '\' -Confirm:$false
        }
    }
    return
}
if ($existing) {
    if ($existing.Actions[0].Arguments -ne $argsText) {
        throw 'Boot recovery already exists with different settings. Remove it explicitly before reinstalling.'
    }
    Write-Output "Boot recovery already installed: $taskName"
    return
}
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw 'Complete foreground setup before installing boot recovery.'
}
$secretPath = Join-Path $root '.secrets\control_plane_api_key.txt'
if (-not (Test-Path -LiteralPath $secretPath -PathType Leaf) -or
    (Get-Item -LiteralPath $secretPath).Length -eq 0) {
    throw 'A configured local key file is required for unattended Secure Tunnel launch.'
}
$taskAction = New-ScheduledTaskAction -Execute $pythonw -Argument $argsText -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $owner
$principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
if ($PSCmdlet.ShouldProcess($taskName, 'Register per-user logon recovery')) {
    Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $taskAction -Trigger $trigger `
        -Principal $principal -Settings $settings -Description 'ComputerPilot opt-in logon recovery; no elevation, no stored password.' | Out-Null
    Write-Output "Boot recovery installed: $taskName (next logon; current runtime unchanged)"
}
