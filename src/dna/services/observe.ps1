# Fixed UI Automation bridge. No user-provided commands, selectors or expected values.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Console]::ReadLine() | ConvertFrom-Json
$dispatched = $false
function Finish-DnaObservation($state, $detail) {
    [Console]::WriteLine((@{state=$state; detail=$detail} | ConvertTo-Json -Compress))
    exit 0
}
function Find-DnaControl($key, $kind) {
    $condition = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::AutomationIdProperty, [string]$key)
    $items = $window.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)
    if ($items.Count -ne 1) { throw 'Missing or ambiguous AutomationId' }
    $item = $items[0]
    $info = $item.Current
    if ($info.ProcessId -ne $proc.Id -or $kind -notcontains $info.ControlType -or
        !$info.IsEnabled -or $info.IsOffscreen -or $info.IsPassword) {
        throw 'Unexpected control type, ownership or visibility'
    }
    return $item
}
function Read-DnaText($item) {
    if ($item.Current.ControlType -eq [Windows.Automation.ControlType]::Edit) {
        return $item.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
    }
    return $item.Current.Name
}

try {
    if ($request.discoveryRoot) {
        $prefix = ([string]$request.discoveryRoot).TrimEnd('\') + '\'
        $found = @()
        foreach ($candidate in Get-Process) {
            try {
                if ($candidate.MainWindowHandle.ToInt64() -and $candidate.Path -and
                    $candidate.Path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
                    $found += @{pid=$candidate.Id; path=$candidate.Path}
                }
            } catch { continue }
        }
        Finish-DnaObservation CANDIDATES $found
    }
    $proc = Get-Process -Id $request.pid
    $stamp = $proc.StartTime.ToUniversalTime().Ticks.ToString()
    $handle = $proc.MainWindowHandle
    if (!$proc.Path -or !$handle.ToInt64()) { Finish-DnaObservation BLOCKED 'No accessible main window' }
    $modules = @($proc.Modules | Where-Object { $_.ModuleName -match '^Qt[56](Widgets|Quick)d?\.dll$' })
    if ($modules.Count -ne 1 -or $modules[0].ModuleName -notmatch '^Qt([56])(Widgets|Quick)d?\.dll$') {
        Finish-DnaObservation BLOCKED 'Missing or mixed Qt runtime'
    }
    $major = $Matches[1]
    $family = $Matches[2]
    if (!$request.stamp) {
        Finish-DnaObservation READY @{stamp=$stamp; path=$proc.Path; qt=$modules[0].FileVersionInfo.FileVersion; major=$major; module=$family}
    }
    if ($stamp -ne $request.stamp -or $proc.Path -ne $request.path -or
        $family -ne $request.module -or $major -ne $request.major) {
        Finish-DnaObservation BLOCKED 'Application identity changed'
    }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $window = [Windows.Automation.AutomationElement]::FromHandle($handle)
    if ($window.Current.ProcessId -ne $proc.Id) { throw 'Owner changed' }
    $textTypes = @([Windows.Automation.ControlType]::Text,[Windows.Automation.ControlType]::Edit)
    $outputs = @()
    foreach ($key in $request.outputs) {
        $output = Find-DnaControl $key $textTypes
        $outputs += $output
        $null = Read-DnaText $output
    }
    $actions = @()
    foreach ($step in $request.steps) {
        if ($step.action -eq 'click') {
            $kind = [Windows.Automation.ControlType]::Button
            $pattern = [Windows.Automation.InvokePattern]::Pattern
        } elseif ($step.action -eq 'set_text') {
            $kind = [Windows.Automation.ControlType]::Edit
            $pattern = [Windows.Automation.ValuePattern]::Pattern
        } else { throw 'Unexpected action' }
        $control = Find-DnaControl $step.target $kind
        $operation = $control.GetCurrentPattern($pattern)
        if ($step.action -eq 'set_text' -and $operation.Current.IsReadOnly) { throw 'Read only' }
        $actions += @{step=$step; element=$control; kind=$kind; operation=$operation}
    }
    foreach ($action in $actions) {
        $current = Find-DnaControl $action.step.target $action.kind
        if (![Windows.Automation.Automation]::Compare($current,$action.element) -or $proc.HasExited) { throw 'Control changed' }
        $before = @($outputs | ForEach-Object { Read-DnaText $_ })
        $dispatched = $true
        if ($action.step.action -eq 'click') { $action.operation.Invoke() }
        else {
            $action.operation.SetValue([string]$action.step.value)
            if ($action.operation.Current.Value -cne $action.step.value) { throw 'Input not confirmed' }
        }
    }
    $previous = $null
    for ($i = 0; $i -lt 12; $i++) {
        Start-Sleep -Milliseconds 150
        $stable = $null -ne $previous
        $changed = $false
        $values = @()
        for ($j = 0; $j -lt $outputs.Count; $j++) {
            $current = Find-DnaControl $request.outputs[$j] $textTypes
            if (![Windows.Automation.Automation]::Compare($current,$outputs[$j])) { throw 'Output replaced' }
            $value = Read-DnaText $current
            if (!$value -or $value.Length -gt 512 -or !$previous -or $previous[$j] -cne $value) { $stable = $false }
            if ($value -cne $before[$j]) { $changed = $true }
            $values += [string]$value
        }
        if ($stable -and $changed -and !$proc.HasExited) { Finish-DnaObservation OBSERVED $values }
        $previous = $values
    }
    Finish-DnaObservation UNKNOWN_OUTCOME 'No stable text change after final action'
} catch {
    if ($dispatched) { Finish-DnaObservation UNKNOWN_OUTCOME 'Observation lost after dispatch' }
    Finish-DnaObservation BLOCKED 'Check PID, access, unique visible AutomationIds and Invoke/Value support'
}
