<#
  Pool Kiosk PC setup: lets the kiosk play sounds, and makes the kiosk start by itself after every reboot.

  Run once on the kiosk PC, signed in as the Windows user the kiosk runs under
  (double-click setup-kiosk-pc.bat, which runs this file).

  What it does
    1. Finds every shortcut that opens the kiosk in Chrome (Startup folder, Desktop, Start menu)
       and adds  --autoplay-policy=no-user-gesture-required  to it, so Chrome may play kiosk sounds.
       A copy of every shortcut is saved next to it as  <name>.lnk.before-sound-setup  first.
    2. If nothing starts the kiosk when Windows signs in, it creates
       "Pool Kiosk.lnk" in this user's Startup folder (Chrome full-screen kiosk mode + sound allowed).
    3. Offers to restart Chrome now so the setting takes effect (Chrome reads it only on a full start).

  Undo:  powershell -ExecutionPolicy Bypass -File setup-kiosk-pc.ps1 -Undo
         (puts every shortcut back from its .before-sound-setup copy, removes the one this script created)

  Safe to run more than once: shortcuts that already have the setting are left alone.
#>
param(
  [string]$KioskUrl = "http://192.168.1.153/kiosk",
  [switch]$Undo
)

$ErrorActionPreference = "Stop"
$Flag      = "--autoplay-policy=no-user-gesture-required"
$Marker    = ".before-sound-setup"
$OwnName   = "Pool Kiosk.lnk"
$KioskHost = ([uri]$KioskUrl).Host
$LogFile   = Join-Path $env:LOCALAPPDATA "pool-kiosk-setup.log"
$shell     = New-Object -ComObject WScript.Shell

function Log($msg) {
  $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
  Write-Host $msg
  Add-Content -Path $LogFile -Value $line
}

$StartupUser = [Environment]::GetFolderPath("Startup")
$StartupAll  = [Environment]::GetFolderPath("CommonStartup")
$Folders = @(
  $StartupUser, $StartupAll,
  [Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("CommonDesktopDirectory"),
  [Environment]::GetFolderPath("StartMenu"), [Environment]::GetFolderPath("CommonStartMenu")
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique

function Find-Chrome {
  $candidates = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
    "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
  )
  foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { return $c } }
  try {
    $reg = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe" -ErrorAction Stop
    if ($reg.'(default)' -and (Test-Path $reg.'(default)')) { return $reg.'(default)' }
  } catch {}
  return $null
}

function Get-KioskShortcuts {
  foreach ($folder in $Folders) {
    $depth = if ($folder -like "*Start Menu*") { 3 } else { 1 }
    Get-ChildItem -Path $folder -Filter *.lnk -Recurse -Depth $depth -ErrorAction SilentlyContinue | ForEach-Object {
      try {
        $lnk = $shell.CreateShortcut($_.FullName)
        $isChrome = $lnk.TargetPath -match "chrome(_proxy)?\.exe$"
        $isKiosk  = ($lnk.Arguments -match [regex]::Escape($KioskHost)) -or ($lnk.Arguments -match "/kiosk")
        if ($isChrome -and $isKiosk) { [pscustomobject]@{ Path = $_.FullName; Link = $lnk } }
      } catch {}
    }
  }
}

Log "===== Pool kiosk PC setup  (user: $env:USERNAME, computer: $env:COMPUTERNAME) ====="

# ---------------------------------------------------------------- Undo
if ($Undo) {
  $backups = foreach ($folder in $Folders) {
    Get-ChildItem -Path $folder -Filter "*$Marker" -Recurse -Depth 3 -ErrorAction SilentlyContinue
  }
  foreach ($b in ($backups | Sort-Object FullName -Unique)) {
    if (-not (Test-Path $b.FullName)) { continue }
    $original = $b.FullName.Substring(0, $b.FullName.Length - $Marker.Length)
    Copy-Item $b.FullName $original -Force
    Remove-Item $b.FullName -Force
    Log "Restored $original"
  }
  $own = Join-Path $StartupUser $OwnName
  if (Test-Path "$own.created-by-setup") {
    Remove-Item $own -Force -ErrorAction SilentlyContinue
    Remove-Item "$own.created-by-setup" -Force
    Log "Removed $own (it was created by this setup)"
  }
  Log "Undo finished. Restart the PC (or Chrome) for it to take effect."
  Read-Host "Press Enter to close"
  exit 0
}

# ---------------------------------------------------------------- 1. existing kiosk shortcuts
$chrome = Find-Chrome
if (-not $chrome) { Log "ERROR: Google Chrome was not found on this PC. Nothing was changed."; Read-Host "Press Enter to close"; exit 1 }
Log "Chrome: $chrome"
Log "Kiosk address: $KioskUrl"

# The Startup folder is inside the Start Menu folder: make sure each shortcut is handled once
$found = @(Get-KioskShortcuts | Sort-Object Path -Unique)
$startupHasKiosk = $false
foreach ($s in $found) {
  if ($s.Path -like "$StartupUser*" -or $s.Path -like "$StartupAll*") { $startupHasKiosk = $true }
  if ($s.Link.Arguments -match [regex]::Escape($Flag)) {
    Log "Already set: $($s.Path)"
    continue
  }
  try {
    if (-not (Test-Path "$($s.Path)$Marker")) { Copy-Item $s.Path "$($s.Path)$Marker" }
    $s.Link.Arguments = ("$Flag " + $s.Link.Arguments).Trim()
    $s.Link.Save()
    Log "Added sound setting to: $($s.Path)"
  } catch {
    Log "Could not change $($s.Path) ($($_.Exception.Message)). If it is in a shared folder, run this setup with 'Run as administrator'."
  }
}
if ($found.Count -eq 0) { Log "No existing Chrome shortcut to the kiosk was found." }

# ---------------------------------------------------------------- 2. auto-start at sign-in
# Other ways the kiosk could already start at sign-in (registry Run keys, scheduled tasks): report them.
$otherStarters = @()
foreach ($key in "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run", "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run") {
  try {
    (Get-ItemProperty $key -ErrorAction Stop).PSObject.Properties | Where-Object {
      $_.Name -notlike "PS*" -and "$($_.Value)" -match "chrome" -and "$($_.Value)" -match "kiosk"
    } | ForEach-Object { $otherStarters += "registry $key : $($_.Name)" }
  } catch {}
}
try {
  Get-ScheduledTask -ErrorAction Stop | Where-Object {
    ($_.Actions | Where-Object { "$($_.Execute) $($_.Arguments)" -match "chrome" -and "$($_.Execute) $($_.Arguments)" -match "kiosk" })
  } | ForEach-Object { $otherStarters += "scheduled task: $($_.TaskName)" }
} catch {}

if ($startupHasKiosk) {
  Log "The kiosk already starts at sign-in from the Startup folder (now with sound allowed)."
} elseif ($otherStarters.Count -gt 0) {
  Log "The kiosk already starts at sign-in another way, so no new Startup shortcut was added:"
  $otherStarters | ForEach-Object { Log "   $_" }
  Log "That launcher was NOT changed. Add $Flag to its command line by hand, or remove it and run this setup again."
} else {
  $own = Join-Path $StartupUser $OwnName
  $lnk = $shell.CreateShortcut($own)
  $lnk.TargetPath = $chrome
  $lnk.Arguments = "$Flag --kiosk --noerrdialogs --disable-session-crashed-bubble --disable-infobars --no-first-run --start-fullscreen `"$KioskUrl`""
  $lnk.WorkingDirectory = Split-Path $chrome
  $lnk.Description = "Pool kiosk (created by setup-kiosk-pc.ps1)"
  $lnk.Save()
  Set-Content -Path "$own.created-by-setup" -Value (Get-Date)
  Log "Created $own : the kiosk now opens by itself every time this user signs in."
}

# Sign-in without a password is needed for a true unattended start after a power cut / reboot.
try {
  $auto = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" -ErrorAction Stop).AutoAdminLogon
  if ("$auto" -ne "1") {
    Log "NOTE: Windows does not sign in automatically on this PC. After a reboot someone must sign in once before the kiosk opens."
    Log "      To change that: press Win+R, type  netplwiz  , untick 'Users must enter a user name and password', OK."
  } else {
    Log "Windows signs in automatically: the kiosk will come up on its own after a reboot."
  }
} catch {}

# ---------------------------------------------------------------- 3. restart Chrome now?
Write-Host ""
$answer = Read-Host "Restart Chrome now so sounds work right away? This closes ALL Chrome windows on this PC. (Y/N)"
if ($answer -match "^[Yy]") {
  Get-Process chrome -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep -Seconds 3
  $start = Get-ChildItem $StartupUser, $StartupAll -Filter *.lnk -ErrorAction SilentlyContinue |
    Where-Object { $l = $shell.CreateShortcut($_.FullName); $l.TargetPath -match "chrome(_proxy)?\.exe$" -and $l.Arguments -match [regex]::Escape($Flag) } |
    Select-Object -First 1
  if ($start) { Start-Process $start.FullName; Log "Chrome restarted from $($start.FullName)" }
  else { Start-Process $chrome -ArgumentList "$Flag --kiosk --noerrdialogs --disable-infobars --no-first-run `"$KioskUrl`""; Log "Chrome restarted in kiosk mode" }
} else {
  Log "Chrome was not restarted. The sound setting takes effect the next time Chrome fully starts (for example after a reboot)."
}

Log "Done. A log of what changed is in $LogFile"
Read-Host "Press Enter to close"
