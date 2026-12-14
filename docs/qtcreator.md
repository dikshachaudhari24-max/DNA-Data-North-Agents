# DNA Lua extension 0.4.1 for Qt Creator 21.0.0 on Windows

Use the installer in this updated checkout. The older 0.4.0 wheel bundles the old extension. Installing that wheel's extension again would restore the faulty editor hook. The dashboard and Python package versions are unchanged by this fix.

## Safe update from dna.disabled

Save work and exit **all** Qt Creator windows. Leave Debugger and its dependent plugins enabled. Keep the Scripting Lua runtime enabled. Lua Language Client is separate and unnecessary for DNA.

The following PowerShell example targets Diksha's existing installation. It backs up only the DNA extension and its External Tool outside the plugin search path. Run this only when the disabled folder is present. Keep Qt Creator closed until the updated installer succeeds.

```powershell
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath 'D:\DNA'
if (Get-Process -Name qtcreator -ErrorAction SilentlyContinue) { throw 'Close Qt Creator first.' }
$cfg = Join-Path $env:APPDATA 'QtProject\qtcreator'
$disabled = Join-Path $cfg 'lua-plugins\dna.disabled'
$active = Join-Path $cfg 'lua-plugins\dna'
$tool = Join-Path $cfg 'externaltools\dna_dashboard.xml'
if (Test-Path -LiteralPath $active) { throw 'An active DNA folder already exists. Stop here.' }
if (!(Test-Path -LiteralPath "$disabled\dna-install.json")) { throw 'Missing DNA manifest.' }
$backup = Join-Path $env:LOCALAPPDATA ("DNA\extension-backups\" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $backup | Out-Null
Copy-Item -LiteralPath $disabled -Destination $backup -Recurse
Copy-Item -LiteralPath $tool -Destination $backup
Write-Output "DNA backup saved at $backup"
Rename-Item -LiteralPath $disabled -NewName 'dna'
try {
    powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\install_qtcreator_plugin.ps1 -DnaExecutable 'D:\DNA\.venv\Scripts\dna.exe'
    if ($LASTEXITCODE) { throw 'DNA update failed.' }
} catch {
    Rename-Item -LiteralPath $active -NewName 'dna.disabled'
    throw
}
```

If the installer refuses a changed file, preserve the manifest and inspect the mismatch. Do not force an overwrite. To disable the extension again, exit Qt Creator and rename `dna` back to `dna.disabled` in the same directory. The XML shortcut may remain available separately. Keep backups outside `lua-plugins`.

## Fresh installation or normal update

Use a local Python 3.12 environment with the dependencies from `pyproject.toml`. For an existing editable checkout with a working `.venv\Scripts\dna.exe`, run the following from the repository root with Qt Creator closed.

```powershell
$installer = (Resolve-Path .\scripts\install_qtcreator_plugin.ps1).Path
$exe = (Resolve-Path .\.venv\Scripts\dna.exe).Path
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $installer -DnaExecutable $exe
```

For offline transfer, supply a wheel built from the corrected checkout with a wheelhouse of dependencies. Verify that the bundled `dna.lua` is version 0.4.1 before using the wheel's installer. The installer records the full CLI and SVG paths. Re-run it after moving the Python environment. An ownership manifest protects all four installed files. The installer refuses an existing `dna.disabled` folder or collisions without a manifest.

## Verify after restarting Qt Creator

1. Select an active project. Open a text source file in **Edit** mode. Designer and an empty workspace have no source-editor toolbar.
2. Look for the orange logo and **DNA** on the right of the editor toolbar. On the verified installation, it sits before the line and column indicators, with AI Chat farther right. Widen the editor or check toolbar overflow if necessary.
3. Switch files, close one editor and reopen it. Verify one button per active editor.
4. Click DNA. **General Messages** should show `dashboard-open --project` with the active root. Confirm that **AI Chat** opens a fresh chat for that exact folder and displays static analysis. This does not authorize a native test. See the [dashboard guide](dashboard.md) for limits.
5. The Tools action and `Ctrl+Alt+D` are additional ways to invoke the same External Tool. If only those work, toolbar acceptance is still pending.

## Diagnosis and verification

Qt Creator 21.0.0 loaded the 0.4.0 DNA script. Its Lua plugin metadata reports `Version = 21.0.0` and `ScriptCompatibleVersion = 15.0.0`. The bundled `tellajoke` script also depends on `lua` version `15.0.0`. The dependency stays unchanged. See the installed developer manual under `share\doc\qtcreator\qtcreator-dev`, especially `lua-extension-meta-qtc.html`, `-texteditor.html`, `-gui.html`, `-utils.html` and `-action.html`.

- The old callback passed the editor supplied to `currentChanged` directly into native insertion. A standalone C++ file reproduced an access violation in `Lua.dll` at offset `0x90b2db`, matching three earlier Application Error records. A diagnostic run reported `TextEditor is not valid` in the binding. Omitting insertion avoided the crash. The fix schedules a callback, resolves the active editor anew, checks for duplicates and removes invalid button references. Lua error handling alone cannot prevent a native access violation. One historical `TextEditor.dll` failure remains unattributed.
- With deferred insertion, the original icon control could occupy a blank toolbar slot. A flat `Gui.PushButton` with `iconPath` and a text label rendered the same SVG visibly. No icon replacement was needed.
- The original `%{CurrentProject:Path}` did not invoke a diagnostic receiver for an active generic workspace. `%{ActiveProject:Path}` passed the correct directory. The command ID `Tools.External.DNA.OpenDashboard` matches XML ID `DNA.OpenDashboard`. The launcher uses a signed version 4 challenge and local POST before opening the chat.

In a separate `-settingspath` profile, the final installer produced one visible button across switching and reopening two standalone C++ editor files. Clicking it opened the actual local dashboard with the correct space-containing project root, fresh chat and read-only analysis. The generic workspace correctly showed BLOCKED. No Qt application was built, launched or tested. Other versions, other platforms and the user's normal profile remain unverified.
