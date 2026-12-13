param(
    [string]$QtCreatorConfigRoot = (Join-Path $env:APPDATA 'QtProject\qtcreator'),
    [string]$DnaExecutable = 'dna'
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$pluginSource = Join-Path $repoRoot 'plugins\qtcreator\dna'
$pluginTarget = Join-Path $QtCreatorConfigRoot 'lua-plugins\dna'
$toolsTarget = Join-Path $QtCreatorConfigRoot 'externaltools'

if (-not (Test-Path -LiteralPath (Join-Path $pluginSource 'dna.lua'))) {
    throw "DNA Qt Creator extension source was not found: $pluginSource"
}
if ([string]::IsNullOrWhiteSpace($DnaExecutable)) {
    throw 'DnaExecutable cannot be blank.'
}

New-Item -ItemType Directory -Path $pluginTarget -Force | Out-Null
New-Item -ItemType Directory -Path $toolsTarget -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $pluginSource 'dna.lua') -Destination $pluginTarget -Force
Copy-Item -LiteralPath (Join-Path $pluginSource 'init.lua') -Destination $pluginTarget -Force
Copy-Item -LiteralPath (Join-Path $pluginSource 'dna-logo.svg') -Destination $pluginTarget -Force

$xml = Get-Content -LiteralPath (Join-Path $pluginSource 'dna_dashboard.xml') -Raw
$escapedExecutable = [System.Security.SecurityElement]::Escape($DnaExecutable)
$xml = $xml.Replace('<path>dna</path>', "<path>$escapedExecutable</path>")
$xmlPath = Join-Path $toolsTarget 'dna_dashboard.xml'
[System.IO.File]::WriteAllText($xmlPath, $xml, [System.Text.UTF8Encoding]::new($false))

Write-Output "Installed DNA Qt Creator 21 Lua extension to $pluginTarget"
Write-Output "Installed the active-project handoff action to $xmlPath"
Write-Output 'Restart Qt Creator. Open Tools > DNA > Open DNA Dashboard, or use Ctrl+Alt+D.'
