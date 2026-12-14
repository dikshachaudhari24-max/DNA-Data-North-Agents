# Fixed UI Automation bridge. No user-provided commands, selectors or expected values.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Console]::ReadLine() | ConvertFrom-Json
$dispatched = $false
function Finish-DnaObservation($state, $detail) {
    [Console]::WriteLine((@{state=$state; detail=$detail} | ConvertTo-Json -Depth 20 -Compress))
    exit 0
}
# Only fixed diagnostics cross the bridge. Never return provider exception text.
function Stop-DnaCheck($reason) {
    $script:failure = "$scope - $reason"
    throw 'Precondition not satisfied'
}
function Test-DnaControl($items, $kind, $owner) {
    if (!$items.Count) { Stop-DnaCheck 'Exact AutomationId missing' }
    if ($items.Count -ne 1) { Stop-DnaCheck 'Ambiguous AutomationId' }
    $info = $items[0].Current
    if ($info.ProcessId -ne $owner) { Stop-DnaCheck 'Wrong process owner' }
    if ($kind -notcontains $info.ControlType) { Stop-DnaCheck 'Control role mismatch' }
    if ($info.IsOffscreen) { Stop-DnaCheck 'Hidden or offscreen control' }
    if (!$info.IsEnabled) { Stop-DnaCheck 'Disabled control' }
    if ($info.IsPassword) { Stop-DnaCheck 'Protected control' }
}
function Get-DnaPattern($item, $pattern, $name) {
    $script:failure = "$scope - $name pattern unavailable"
    $result = $item.GetCurrentPattern($pattern)
    if (!$result) { Stop-DnaCheck "$name pattern unavailable" }
    return $result
}
function Find-DnaControl($key, $kind) {
    $script:failure = "$scope - UIA lookup or control access denied"
    $condition = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::AutomationIdProperty, [string]$key)
    $items = $window.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)
    Test-DnaControl $items $kind $proc.Id
    return $items[0]
}
function Read-DnaText($item) {
    if ($item.Current.ControlType -eq [Windows.Automation.ControlType]::Edit) {
        return (Get-DnaPattern $item ([Windows.Automation.ValuePattern]::Pattern) Value).Current.Value
    }
    $script:failure = "$scope - cannot read accessible name"
    return $item.Current.Name
}

try {
    if ($request.inspectPid) {
        $scope = 'Runtime inspection'
        $failure = 'Process - PID not found or access denied'
        $proc = Get-Process -Id ([int]$request.inspectPid)
        $failure = 'Process - cannot verify start time'
        $stamp = $proc.StartTime.ToUniversalTime().Ticks.ToString()
        $failure = 'Process - executable inaccessible'
        if (!$proc.Path) { Stop-DnaCheck 'Missing executable path' }
        if ($request.expectedPath -and $proc.Path -ne $request.expectedPath) { Stop-DnaCheck 'Executable changed' }
        if ($request.expectedStamp -and $stamp -ne $request.expectedStamp) { Stop-DnaCheck 'Start time changed' }
        $handle = $proc.MainWindowHandle
        if (!$handle.ToInt64()) { Finish-DnaObservation BLOCKED 'No accessible main window' }
        $modules = @($proc.Modules | Where-Object { $_.ModuleName -match '^Qt[56](Widgets|Quick)d?\.dll$' })
        if ($modules.Count -ne 1 -or $modules[0].ModuleName -notmatch '^Qt([56])(Widgets|Quick)d?\.dll$') { Finish-DnaObservation BLOCKED 'Missing or mixed Qt runtime' }
        $major = $Matches[1]; $family = $Matches[2]
        Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
        $window = [Windows.Automation.AutomationElement]::FromHandle($handle)
        if ($window.Current.ProcessId -ne $proc.Id) { Stop-DnaCheck 'Main window owner changed' }
        $all = $window.FindAll([Windows.Automation.TreeScope]::Subtree, [Windows.Automation.Condition]::TrueCondition)
        $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
        $inventory = @(); $limited = $false; $metadataLimited = $false; $timedOut = $false; $maximum = 500
        $deadline = [DateTime]::UtcNow.AddSeconds(6)
        for ($i=0; $i -lt $all.Count; $i++) {
            if ([DateTime]::UtcNow -ge $deadline) { $timedOut=$true; break }
            if ($inventory.Count -ge $maximum) { $limited=$true; break }
            try {
                $e=$all.Item($i); $c=$e.Current
                if ($c.ProcessId -ne $proc.Id -or $c.ControlType -eq [Windows.Automation.ControlType]::Custom) { continue }
                $id=[string]$c.AutomationId; $name=[string]$c.Name
                if ($id.Length -gt 512) { $metadataLimited=$true; continue }
                if ($name.Length -gt 512) { $name=$name.Substring(0,512); $metadataLimited=$true }
                if (!$id -and !$name) { continue }
                $patterns=@(); $actions=@(); $observations=@()
                $supportedIds = @($e.GetSupportedPatterns())
                foreach ($pair in @(@('Invoke',[Windows.Automation.InvokePattern]::Pattern),@('Value',[Windows.Automation.ValuePattern]::Pattern),@('Text',[Windows.Automation.TextPattern]::Pattern),@('Selection',[Windows.Automation.SelectionPattern]::Pattern),@('SelectionItem',[Windows.Automation.SelectionItemPattern]::Pattern),@('Toggle',[Windows.Automation.TogglePattern]::Pattern),@('ExpandCollapse',[Windows.Automation.ExpandCollapsePattern]::Pattern),@('RangeValue',[Windows.Automation.RangeValuePattern]::Pattern))) {
                    if ($supportedIds -contains $pair[1]) { $patterns += $pair[0] }
                }
                if ($patterns -contains 'Invoke' -and $c.ControlType -eq [Windows.Automation.ControlType]::Button -and $c.IsEnabled) { $actions += 'click' }
                if ($patterns -contains 'Value' -and $c.ControlType -eq [Windows.Automation.ControlType]::Edit) { $observations += 'value'; $actions += 'set_text' }
                if ($c.ControlType -eq [Windows.Automation.ControlType]::Text -or $c.ControlType -eq [Windows.Automation.ControlType]::Edit) { $observations += 'text' }
                $rid=@($e.GetRuntimeId() | ForEach-Object { [string]$_ }) -join '.'
                $parents=@(); $parent=$walker.GetParent($e); $depth=0
                while ($null -ne $parent -and $depth -lt 16) {
                    $pc=$parent.Current
                    if ($pc.ProcessId -ne $proc.Id) { break }
                    $parents = ,@{automation_id=[string]$pc.AutomationId; accessible_name=[string]$pc.Name; control_type=$pc.ControlType.ProgrammaticName} + $parents
                    if ([Windows.Automation.Automation]::Compare($parent,$window)) { break }
                    $parent=$walker.GetParent($parent); $depth++
                }
                $readOnly=$null
                if ($patterns -contains 'Value') { try { $vp=$null; if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$vp)) { $readOnly=[bool]$vp.Current.IsReadOnly } } catch {} }
                $inventory += @{automation_id=$id; accessible_name=$name; control_type=$c.ControlType.ProgrammaticName; process_id=$c.ProcessId; parent_automation_id=$(if($parents.Count){$parents[-1].automation_id}else{$null}); parent_accessible_name=$(if($parents.Count){$parents[-1].accessible_name}else{$null}); parent_control_type=$(if($parents.Count){$parents[-1].control_type}else{$null}); hierarchy=$parents + @(@{automation_id=$id; accessible_name=$name; control_type=$c.ControlType.ProgrammaticName}); window=@{automation_id=[string]$window.Current.AutomationId; accessible_name=[string]$window.Current.Name; control_type=$window.Current.ControlType.ProgrammaticName}; enabled=$c.IsEnabled; is_offscreen=$c.IsOffscreen; supported_patterns=$patterns; supported_actions=$actions; supported_observations=$observations; read_only=$readOnly; runtime_id=$rid; evidence_type='runtime_uia'}
            } catch { continue }
        }
        $proc.Refresh()
        if ($proc.HasExited -or $proc.StartTime.ToUniversalTime().Ticks.ToString() -ne $stamp -or $proc.Path -ne $request.expectedPath -or $proc.MainWindowHandle.ToInt64() -ne $handle.ToInt64()) { Stop-DnaCheck 'Process identity changed during inspection' }
        $limitations = [System.Collections.Generic.List[string]]::new()
        if ($limited) { $limitations.Add('Control limit reached') }
        if ($timedOut) { $limitations.Add('Runtime inspection time limit reached') }
        if ($metadataLimited) { $limitations.Add('Runtime metadata size limit reached') }
        Finish-DnaObservation INSPECTED @{pid=$proc.Id; path=$proc.Path; stamp=$stamp; handle=$handle.ToInt64(); qt=$modules[0].FileVersionInfo.FileVersion; major=$major; module=$family; controls=@($inventory); complete=(!$limited -and !$timedOut -and !$metadataLimited); limitations=@($limitations.ToArray())}
    }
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
    $scope = "Process"
    $failure = "Process - PID not found or access denied"
    $proc = Get-Process -Id $request.pid
    $failure = "Process - cannot verify start time"
    $stamp = $proc.StartTime.ToUniversalTime().Ticks.ToString()
    $failure = "Process - executable inaccessible"
    if (!$proc.Path) { Stop-DnaCheck 'Missing executable path' }
    $failure = "Window - cannot access main handle"
    $handle = $proc.MainWindowHandle
    if (!$handle.ToInt64()) { Finish-DnaObservation BLOCKED 'No accessible main window' }
    $failure = "Runtime - module inspection denied"
    $modules = @($proc.Modules | Where-Object { $_.ModuleName -match '^Qt[56](Widgets|Quick)d?\.dll$' })
    if ($modules.Count -ne 1 -or $modules[0].ModuleName -notmatch '^Qt([56])(Widgets|Quick)d?\.dll$') {
        Finish-DnaObservation BLOCKED 'Missing or mixed Qt runtime'
    }
    $major = $Matches[1]
    $family = $Matches[2]
    if (!$request.stamp) {
        Finish-DnaObservation READY @{stamp=$stamp; handle=$handle.ToInt64(); path=$proc.Path; qt=$modules[0].FileVersionInfo.FileVersion; major=$major; module=$family}
    }
    if ($stamp -ne $request.stamp) { Stop-DnaCheck 'Start time changed' }
    if ($proc.Path -ne $request.path) { Stop-DnaCheck 'Executable changed' }
    if ($handle.ToInt64() -ne $request.handle) { Stop-DnaCheck 'Main window changed' }
    if ($family -ne $request.module -or $major -ne $request.major) {
        Stop-DnaCheck 'Qt runtime changed'
    }
    $failure = "Window - UI Automation unavailable"
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $failure = "Window - inaccessible or ownership unknown"
    $window = [Windows.Automation.AutomationElement]::FromHandle($handle)
    if ($window.Current.ProcessId -ne $proc.Id) { Stop-DnaCheck 'Main window owner changed' }
    $textTypes = @([Windows.Automation.ControlType]::Text,[Windows.Automation.ControlType]::Edit)
    $outputs = @()
    foreach ($key in $request.outputs) {
        $scope = "Output $($outputs.Count + 1)"
        $output = Find-DnaControl $key $textTypes
        $outputs += $output
        $null = Read-DnaText $output
    }
    $actions = @()
    foreach ($step in $request.steps) {
        $scope = "Action $($actions.Count + 1)"
        if ($step.action -eq 'click') {
            $kind = [Windows.Automation.ControlType]::Button
            $pattern = [Windows.Automation.InvokePattern]::Pattern
        } elseif ($step.action -eq 'set_text') {
            $kind = [Windows.Automation.ControlType]::Edit
            $pattern = [Windows.Automation.ValuePattern]::Pattern
        } else { Stop-DnaCheck 'Unsupported action' }
        $control = Find-DnaControl $step.target $kind
        $name = if ($step.action -eq 'click') { 'Invoke' } else { 'Value' }
        $operation = Get-DnaPattern $control $pattern $name
        $failure = "$scope - cannot verify write access"
        if ($step.action -eq 'set_text' -and $operation.Current.IsReadOnly) { Stop-DnaCheck 'Read-only input' }
        $actions += @{scope=$scope; step=$step; element=$control; kind=$kind; operation=$operation}
    }
    foreach ($action in $actions) {
        $scope = $action.scope
        $current = Find-DnaControl $action.step.target $action.kind
        $failure = "$scope - cannot verify control identity"
        if (![Windows.Automation.Automation]::Compare($current,$action.element) -or $proc.HasExited) { Stop-DnaCheck 'Control changed or process exited' }
        $before = @(
            for ($j = 0; $j -lt $outputs.Count; $j++) {
                $scope = "Output $($j + 1)"
                $same = Find-DnaControl $request.outputs[$j] $textTypes
                if (![Windows.Automation.Automation]::Compare($same,$outputs[$j])) { Stop-DnaCheck 'Output changed' }
                [string](Read-DnaText $same)
            }
        )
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
    Finish-DnaObservation BLOCKED $failure
}
