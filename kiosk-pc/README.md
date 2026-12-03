# Kiosk PC setup (Windows)

`setup-kiosk-pc.bat` + `setup-kiosk-pc.ps1` — run **once** on the kiosk PC, signed in as the Windows
user the kiosk runs under. Copy both files into one folder and double-click the `.bat`.

- Adds `--autoplay-policy=no-user-gesture-required` to every Chrome shortcut that opens the kiosk
  (Startup folder, Desktop, Start menu), so Chrome may play kiosk sounds without a screen touch.
  Each changed shortcut is backed up next to itself as `*.lnk.before-sound-setup`.
- If nothing starts the kiosk at sign-in, creates `Pool Kiosk.lnk` in the user's Startup folder
  (Chrome `--kiosk` on `http://192.168.1.153/kiosk`), so the kiosk opens after every reboot.
  If a registry Run entry or scheduled task already starts it, that is reported, not changed.
- Warns if Windows doesn't sign in automatically (needed for a fully unattended start).
- Offers to restart Chrome so the setting applies immediately.
- Log: `%LOCALAPPDATA%\pool-kiosk-setup.log`. Undo: `setup-kiosk-pc.bat -Undo`.
- Different kiosk address: `setup-kiosk-pc.bat -KioskUrl http://x.x.x.x/kiosk`.
