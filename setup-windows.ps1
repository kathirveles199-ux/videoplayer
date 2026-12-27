<#
Sets up the video player on a Windows server, or updates it after its files were replaced.
Run it from an administrator PowerShell window:
    powershell -ExecutionPolicy Bypass -File C:\VideoPlayer\setup-windows.ps1

It downloads Python and Caddy into the "runtime" folder, asks for the settings, opens port 80 and
the HTTPS port in Windows Firewall, stops the computer sleeping, and starts the app at every start-up.
#>
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # Windows PowerShell downloads very slowly while drawing progress
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$pythonVersion = '3.13.17'
$pythonHash = '0e667928bb4f19573c6cd88f65133b2e07b243a5c716f335b56aa66bb9ec6f82328256d22c3a29e23a0276ac5c6a6d786211feab524890ad1e56629196c6b29c'
$caddyVersion = '2.11.9'
$caddyHash = '98753d5d42650383d00619ac70917a217141f9e92314185bf6c1b8b439cfcfdf8393da0ebb4675c8cb3b23d29a19aabe99dc5aca64fa1bfc3a1ba22509b06871'

$root = $PSScriptRoot
$runtime = Join-Path $root 'runtime'
$settingsFile = Join-Path $root 'settings.env'
$taskNames = 'VideoPlayer App', 'VideoPlayer Web'
$account = 'NT AUTHORITY\LOCAL SERVICE'  # an account with few rights, since the app faces the internet
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Stop-WithMessage($text) {
    Write-Host ''
    Write-Host $text -ForegroundColor Red
    exit 1
}

function Get-Verified($url, $hash, $target) {
    Write-Host "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $target -UseBasicParsing
    if ((Get-FileHash -Path $target -Algorithm SHA512).Hash -ne $hash) {
        Stop-WithMessage "The download from $url is not the expected file, so it was not used. Try again later."
    }
}

function Read-Setting($settings, $name, $question, $default) {
    $current = $settings[$name]
    if (-not $current) { $current = $default }
    while ($true) {
        if ($current) { $answer = Read-Host "$question [$current]" } else { $answer = Read-Host $question }
        if (-not $answer) { $answer = $current }
        if ($answer) {
            $settings[$name] = $answer.Trim()
            return
        }
    }
}

function Invoke-Checked($program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage "$program failed (code $LASTEXITCODE)." }
}

$identity = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Stop-WithMessage 'Open PowerShell with "Run as administrator", then run this again.'
}
if ($root -like "$env:SystemDrive\Users\*") {
    Stop-WithMessage 'Move this folder out of your user folder first, for example to C:\VideoPlayer. The app runs under its own account, which cannot read user folders.'
}

# --- Settings ---
$settings = @{}
if (Test-Path $settingsFile) {
    foreach ($line in [IO.File]::ReadAllLines($settingsFile)) {
        $name, $value = $line -split '=', 2
        if ($value) { $settings[$name] = $value }
    }
}
Write-Host 'Press Enter to keep a value shown in [brackets].'
Read-Setting $settings 'DOMAIN' 'Web address for the app, such as videos.example.com' ''
$settings['DOMAIN'] = $settings['DOMAIN'] -replace '^https?://', '' -replace '/.*$', ''
if ($settings['DOMAIN'] -match '^(.+):(\d+)$') { $settings['DOMAIN'] = $Matches[1]; $settings['HTTPS_PORT'] = $Matches[2] }
if ($settings['DOMAIN'] -notmatch '^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$') { Stop-WithMessage "'$($settings['DOMAIN'])' is not a web address." }
Read-Setting $settings 'HTTPS_PORT' 'HTTPS port (443, or another such as 8443 if the router already sends 443 to another device)' '443'
$port = 0
if (-not [int]::TryParse($settings['HTTPS_PORT'], [ref]$port) -or $port -lt 1 -or $port -gt 65535 -or $port -in 80, 8000, 2019) {
    Stop-WithMessage "'$($settings['HTTPS_PORT'])' cannot be the HTTPS port. Use 443 or 8443."
}
$settings['HTTPS_PORT'] = "$port"
$site = $settings['DOMAIN']
if ($port -ne 443) { $site = "${site}:$port" }
Read-Setting $settings 'APP_NAME' 'Name of the app, the same as on the Google branding page' 'AMMAN AUDIO LIBRARY'
Read-Setting $settings 'OWNER_EMAIL' 'Google address of the admin' ''
Read-Setting $settings 'CONTACT_EMAIL' 'Contact email, which anyone can read on the privacy page' $settings['OWNER_EMAIL']
Read-Setting $settings 'GOOGLE_CLIENT_ID' 'Google client ID' ''
Read-Setting $settings 'GOOGLE_CLIENT_SECRET' 'Google client secret' ''
Read-Setting $settings 'DATA_DIR' 'Folder for videos and progress (choose a disk with plenty of space)' (Join-Path $root 'data')
$data = $settings['DATA_DIR'].TrimEnd('\')
# The folder's permissions are replaced below, so it must be one that only this app uses.
if ($data -notmatch '^[A-Za-z]:\\.+' -or $data -eq $root) { Stop-WithMessage 'The data folder must be a folder of its own, such as D:\VideoPlayerData.' }
if ((Test-Path $data) -and -not (Test-Path (Join-Path $data 'Caddyfile')) -and (Get-ChildItem -Force $data | Select-Object -First 1)) {
    Stop-WithMessage "$data already has other files in it. Choose a new or empty folder."
}
$settings['DATA_DIR'] = $data
if (-not $settings['APP_SECRET_KEY']) {
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $settings['APP_SECRET_KEY'] = -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

# --- Stop the running copy, if any ---
foreach ($task in $taskNames) {
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $task }
}
Start-Sleep -Seconds 2
$busy = Get-NetTCPConnection -State Listen -LocalPort 80, $port -ErrorAction SilentlyContinue | Select-Object -First 1
if ($busy) {
    $user = (Get-Process -Id $busy.OwningProcess -ErrorAction SilentlyContinue).ProcessName
    Stop-WithMessage "Port $($busy.LocalPort) is already used by '$user'. If this server runs another website (IIS shows as 'System'), stop it first or use another computer."
}

# --- Python and Caddy ---
New-Item -ItemType Directory -Force -Path $runtime, $data | Out-Null
$pythonDir = Join-Path $runtime "python-$pythonVersion"
$python = Join-Path $pythonDir 'tools\python.exe'
if (-not (Test-Path $python)) {
    $zip = Join-Path $runtime 'python.zip'
    Get-Verified "https://api.nuget.org/v3-flatcontainer/python/$pythonVersion/python.$pythonVersion.nupkg" $pythonHash $zip
    Expand-Archive -Path $zip -DestinationPath $pythonDir -Force
}
$caddyDir = Join-Path $runtime "caddy-$caddyVersion"
$caddy = Join-Path $caddyDir 'caddy.exe'
if (-not (Test-Path $caddy)) {
    $zip = Join-Path $runtime 'caddy.zip'
    Get-Verified "https://github.com/caddyserver/caddy/releases/download/v$caddyVersion/caddy_${caddyVersion}_windows_amd64.zip" $caddyHash $zip
    Expand-Archive -Path $zip -DestinationPath $caddyDir -Force
}
Write-Host 'Installing the parts the app needs'
Invoke-Checked $python @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', (Join-Path $root 'requirements.txt'))

# --- Files ---
$lines = $settings.Keys | Sort-Object | ForEach-Object { "$_=$($settings[$_])" }
[IO.File]::WriteAllLines($settingsFile, [string[]]$lines, $utf8)
$caddyFile = Join-Path $data 'Caddyfile'
$forward = $data -replace '\\', '/'
$tls = ''
$redirect = ''
if ($port -ne 443) {
    # Port 443 of this address reaches another device, so the certificate can only be checked over port 80.
    $tls = @"
	tls {
		issuer acme {
			disable_tlsalpn_challenge
		}
	}

"@
    $redirect = @"

http://$($settings['DOMAIN']) {
	redir https://$site{uri}
}
"@
}
$caddyText = @"
{
	storage file_system "$forward/certificates"
	log {
		output file "$forward/web.log"
	}
}
$site {
$tls	reverse_proxy 127.0.0.1:8000
}$redirect
"@
[IO.File]::WriteAllText($caddyFile, $caddyText, $utf8)

# Only administrators and the app's own account may read the settings and the data.
# *S-1-5-19 is Local Service, *S-1-5-18 is System and *S-1-5-32-544 is Administrators in any language of Windows.
Invoke-Checked 'icacls' @($root, '/grant', '*S-1-5-19:(OI)(CI)RX', '/Q')
Invoke-Checked 'icacls' @($settingsFile, '/inheritance:r', '/grant:r', '*S-1-5-19:R', '*S-1-5-18:F', '*S-1-5-32-544:F', '/Q')
Invoke-Checked 'icacls' @($data, '/inheritance:r', '/grant:r', '*S-1-5-19:(OI)(CI)M', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '/Q')

# --- Windows ---
Get-NetFirewallRule -DisplayName 'VideoPlayer *' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
foreach ($rule in @(@('TCP', 80), @('TCP', $port), @('UDP', $port))) {
    $ruleName = "VideoPlayer $($rule[0]) $($rule[1])"
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol $rule[0] -LocalPort $rule[1] | Out-Null
}
# With Fast Startup, 'Shut down' only hibernates Windows, and start-up tasks may not run the next morning.
Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled -Value 0 -Type DWord
Invoke-Checked 'powercfg' @('/change', 'standby-timeout-ac', '0')

$options = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $account -LogonType ServiceAccount
# Start with Windows, before anyone signs in, and check every 5 minutes that the app is still running.
$trigger = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5))
)
$appAction = New-ScheduledTaskAction -Execute $python -Argument "`"$(Join-Path $root 'serve.py')`"" -WorkingDirectory $root
$webAction = New-ScheduledTaskAction -Execute $caddy -Argument "run --config `"$caddyFile`" --adapter caddyfile" -WorkingDirectory $data
Register-ScheduledTask -TaskName $taskNames[0] -Action $appAction -Trigger $trigger -Principal $principal -Settings $options -Force | Out-Null
Register-ScheduledTask -TaskName $taskNames[1] -Action $webAction -Trigger $trigger -Principal $principal -Settings $options -Force | Out-Null
foreach ($task in $taskNames) { Start-ScheduledTask -TaskName $task }

# --- Check ---
$ready = $false
foreach ($attempt in 1..30) {
    Start-Sleep -Seconds 1
    try {
        if ((Invoke-WebRequest -Uri 'http://127.0.0.1:8000/health' -UseBasicParsing -TimeoutSec 3).Content -eq 'ok') { $ready = $true; break }
    } catch { }
}
if (-not $ready) { Stop-WithMessage "The app did not start. The reason is in $data\app.log" }
if (-not (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)) { Stop-WithMessage "The web server did not start. The reason may be in $data\web.log" }

Write-Host ''
Write-Host 'The app is running on this server and will start with Windows.' -ForegroundColor Green
Write-Host "Its address is https://$site"
Write-Host "It opens from the internet once the domain points here and the router forwards ports 80 and $port to this server. See README.md."
Write-Host "In Google Cloud, the authorised redirect URI must be https://$site/auth/callback"
