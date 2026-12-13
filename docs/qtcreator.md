# Qt Creator connection for DNA 0.3.0

The integration targets the Windows Qt Creator **21.0.0** Lua runtime. The installed developer reference documents `editors.text.currentChanged`, `TextEditor.currentEditor()`, `Gui.ToolButton` and `insertExtraToolBarWidget(TextEditor.Side.Right, ...)`. The logo belongs to a **text editor toolbar**. Open a source file in Edit mode. Designer and empty workspaces have no such toolbar. No C++ plugin SDK was found locally. Other versions and platforms remain unverified.

## Install or update

Use a local Python 3.12 environment with the dependencies in `pyproject.toml`. For an offline machine transfer the DNA wheel and a wheelhouse containing those dependencies. The DNA wheel alone does not include third-party packages. From the directory containing the wheel, run the following in PowerShell.

```powershell
py -3.12 -m venv .venv
$envRoot = (Resolve-Path .\.venv).Path
& "$envRoot\Scripts\python.exe" -m pip install --no-index --find-links .\wheelhouse --upgrade .\dna_data_north_agents-0.3.0-py3-none-any.whl
$installer = "$envRoot\share\dna\scripts\install_qtcreator_plugin.ps1"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $installer -DnaExecutable "$envRoot\Scripts\dna.exe"
```

For an existing editable checkout with dependencies installed, use `.\scripts\install_qtcreator_plugin.ps1` as the installer. The installer records the full CLI path in the external tool and the installed SVG path in the Lua module. Re-run the installer after upgrading DNA or moving its environment. A manifest protects changed files on subsequent updates. Never install inside a Qt project.

1. Finish your edits and restart Qt Creator. Enable Lua and DNA under **Help > About Plugins** if disabled. Restart after changing plugin settings.
2. Select the intended active project. Open a text source file and look on the right of its editor toolbar for the DNA logo. The additional shortcut is `Ctrl+Alt+D`.
3. Click the logo. Verify a fresh chat opens with the correct name and full path. Review the [desktop workflow](dashboard.md) before authorizing a run.

For removal, close Qt Creator, run the following from the same environment, then restart the IDE.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $installer -Uninstall
```

Removal checks the recorded hashes and removes only the four installed DNA files and their manifest. Chats and PDFs stay in local application data.

## Handoff and troubleshooting

The external tool expands `%{CurrentProject:Path}` and runs `dashboard-open --project` with the project root. The launcher probes API version 3 and a fresh signed challenge over IPv4 loopback, with proxies and redirects disabled. It skips occupied incompatible ports in the range 8765 through 8774. A compatible server receives the path via an authenticated POST. Only local identifiers appear in the browser URL. The launcher asks the default browser to open the chat. Browser tab reuse depends on browser policy.

The installed IDE's `qtc.extensionsystem*=true` diagnostic identified these paths.

- `%APPDATA%\QtProject\qtcreator\lua-plugins` for per-user scripts
- `%LOCALAPPDATA%\QtProject\qtcreator\x86_64\plugins\21.0.0` for version-specific plugins
- `lib\qtcreator\plugins` and `share\qtcreator\lua-plugins` under the IDE installation

Check `%APPDATA%\QtProject\qtcreator\externaltools\dna_dashboard.xml` and the plugin status if the action is missing. Avoid restarting an IDE that has unsaved edits.

An isolated profile passed installation, update and uninstall. Tests checked the toolbar declaration, action ID, external-tool template, simulated macro expansion for paths containing spaces, fresh chats and authenticated loopback handoff with browser opening intercepted. The user extension was updated. The live toolbar, Qt Creator macro expansion, click, browser display and restart still require visual acceptance.
