param(
    [string]$QtCreatorConfigRoot = (Join-Path $env:APPDATA 'QtProject\qtcreator'),
    [string]$DnaExecutable,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$pluginSource = Join-Path $repoRoot 'plugins\qtcreator\dna'
$pluginTarget = Join-Path $QtCreatorConfigRoot 'lua-plugins\dna'
$toolsTarget = Join-Path $QtCreatorConfigRoot 'externaltools'

$xmlPath = Join-Path $toolsTarget 'dna_dashboard.xml'
$manifest = Join-Path $pluginTarget 'dna-install.json'
$owned = @((Join-Path $pluginTarget 'dna.lua'), (Join-Path $pluginTarget 'init.lua'),
           (Join-Path $pluginTarget 'dna-logo.svg'), $xmlPath)
foreach ($location in @($QtCreatorConfigRoot, (Split-Path $pluginTarget), $pluginTarget, $toolsTarget, $manifest) + $owned) {
    if ((Test-Path -LiteralPath $location) -and ((Get-Item -LiteralPath $location).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing linked installation path $location"
    }
}
if (Test-Path -LiteralPath $manifest) {
    $hashes = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    foreach ($file in $owned) {
        $name = Split-Path -Leaf $file
        if ((Get-FileHash -LiteralPath $file).Hash -ne $hashes.$name) {
            throw "Preserving changed file $file"
        }
    }
    if ($Uninstall) {
        foreach ($file in $owned) { Remove-Item -LiteralPath $file }
        Remove-Item -LiteralPath $manifest
        Write-Output 'DNA extension uninstalled. Restart Qt Creator.'
        return
    }
} elseif ($Uninstall) {
    throw 'No DNA installation manifest was found.'
} elseif (($owned | Where-Object { Test-Path -LiteralPath $_ })) {
    if (!(Test-Path -LiteralPath $owned[0]) -or !(Test-Path -LiteralPath $xmlPath) -or
        !(Select-String -LiteralPath $owned[0] -SimpleMatch 'Id = "dnaqtcreator"') -or
        !(Select-String -LiteralPath $xmlPath -SimpleMatch '<externaltool id="DNA.OpenDashboard">')) {
        throw 'Unrecognized installation. Preserving existing files.'
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $pluginSource 'dna.lua'))) {
    throw "DNA Qt Creator extension source was not found: $pluginSource"
}
if ([string]::IsNullOrWhiteSpace($DnaExecutable)) {
    $repoVenvDna = Join-Path $repoRoot '.venv\Scripts\dna.exe'
    if (Test-Path -LiteralPath $repoVenvDna -PathType Leaf) {
        $DnaExecutable = $repoVenvDna
    } else {
        $dnaOnPath = Get-Command dna -ErrorAction SilentlyContinue
        if ($dnaOnPath) {
            $DnaExecutable = $dnaOnPath.Source
        } else {
            throw 'DNA CLI was not found. Pass -DnaExecutable with the full path to dna.exe.'
        }
    }
}

$DnaExecutable = (Get-Item -LiteralPath $DnaExecutable -ErrorAction Stop).FullName
if ($DnaExecutable -notmatch '^[A-Za-z]:\\.*\\dna\.exe$') { throw 'Expected a local dna.exe' }
New-Item -ItemType Directory -Path $pluginTarget -Force | Out-Null
New-Item -ItemType Directory -Path $toolsTarget -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $pluginSource 'dna.lua') -Destination $pluginTarget -Force
$init = Get-Content -LiteralPath (Join-Path $pluginSource 'init.lua') -Raw
$icon = [IO.Path]::GetFullPath($owned[2]).Replace('\', '/')
[IO.File]::WriteAllText($owned[1], $init.Replace('@DNA_ICON@', $icon), [Text.UTF8Encoding]::new($false))
Copy-Item -LiteralPath (Join-Path $pluginSource 'dna-logo.svg') -Destination $pluginTarget -Force

$xml = Get-Content -LiteralPath (Join-Path $pluginSource 'dna_dashboard.xml') -Raw
$escapedExecutable = [System.Security.SecurityElement]::Escape($DnaExecutable)
$xml = $xml.Replace('<path>dna</path>', "<path>$escapedExecutable</path>")
$xmlPath = Join-Path $toolsTarget 'dna_dashboard.xml'
[System.IO.File]::WriteAllText($xmlPath, $xml, [System.Text.UTF8Encoding]::new($false))

$hashes = @{}
foreach ($file in $owned) { $hashes[(Split-Path -Leaf $file)] = (Get-FileHash -LiteralPath $file).Hash }
$hashes | ConvertTo-Json | Set-Content -LiteralPath $manifest -Encoding UTF8
Write-Output "Installed extension files at $pluginTarget for $DnaExecutable"
Write-Output 'Restart Qt Creator 21 with Lua enabled. Open a text editor and check the right toolbar.'
