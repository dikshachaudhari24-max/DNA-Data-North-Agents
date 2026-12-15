# Fixed UI Automation bridge. No user-provided commands, selectors or expected values.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Console]::ReadLine() | ConvertFrom-Json
$dispatched = $false
$dispatchCount = 0
$clock = [Diagnostics.Stopwatch]::StartNew()
$actionEvidence = @()
$samples = @()
$resolutions = @{}
$stateBaseline = $null
function Finish-DnaObservation($state, $detail) {
    if ($request.reportResolution -eq $true -and $request.stamp -and !$request.resolveOnly) {
        $detail = @{execution_evidence=@{binding=$request.evidenceBinding; actions=@($actionEvidence); samples=@($samples); state_baseline=$stateBaseline; outcome=$state}; observation=$detail; resolution=@{targets=$resolutions; dispatched=$dispatched; dispatch_count=$dispatchCount; status=$state; reason=$(if($state -ne 'OBSERVED'){$detail}else{$null})}}
    }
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
    if (!$request.stateOnly) {
        if ($info.IsOffscreen) { Stop-DnaCheck 'Hidden or offscreen control' }
        if (!$info.IsEnabled) { Stop-DnaCheck 'Disabled control' }
    }
    if ($info.IsPassword) { Stop-DnaCheck 'Protected control' }
}
function Get-DnaPattern($item, $pattern, $name) {
    $script:failure = "$scope - $name pattern unavailable"
    $result = $item.GetCurrentPattern($pattern)
    if (!$result) { Stop-DnaCheck "$name pattern unavailable" }
    return $result
}
function Find-DnaControl($key, $kind) {
    $proc.Refresh()
    if ($proc.HasExited -or $proc.StartTime.ToUniversalTime().Ticks.ToString() -ne $request.stamp -or $proc.Path -ne $request.path) { Stop-DnaCheck 'PROCESS_MISMATCH: process identity changed' }
    if ($proc.MainWindowHandle.ToInt64() -ne $request.handle) { Stop-DnaCheck 'WINDOW_MISMATCH: main window changed' }
    $script:failure = "$scope - UIA lookup or control access denied"
    $property = $request.controls.PSObject.Properties[[string]$key]
    if (!$property) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: target contract missing' }
    $contract = $property.Value
    if ($contract.static_id -cne $key) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: malformed target contract' }
    $all = $window.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
    if ($all.Count -gt 500) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: control bound exceeded' }
    $items = @()
    $rejection = 'NOT_FOUND: no identity candidate'
    $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
    foreach ($candidate in $all) {
        $c = $candidate.Current
        $id = [string]$c.AutomationId
        $reviewed = $contract.runtime
        # Exact IDs may use any separator. Dot-qualified leaf matching is only a
        # candidate mechanism and requires the static structural contract below.
        $identityMatch = if ($reviewed.automation_id) { $id -ceq $reviewed.automation_id } else {
            $id -ceq $key -or ($contract.hierarchy.Count -gt 1 -and $id.EndsWith('.' + $key, [StringComparison]::Ordinal))
        }
        if (!$identityMatch) { continue }
        if ($c.ProcessId -ne $proc.Id) { Stop-DnaCheck 'PROCESS_MISMATCH: candidate owner' }
        if ($kind -notcontains $c.ControlType) { $rejection='UNSUPPORTED_CAPABILITY: control role'; continue }
        if ($contract.window_id -and $window.Current.AutomationId -cne $contract.window_id) { $rejection='WINDOW_MISMATCH: owning window'; continue }
        $parents = @(); $parent = $walker.GetParent($candidate); $depth = 0
        while ($null -ne $parent -and $depth -lt 16) {
            if ($parent.Current.ProcessId -ne $proc.Id) { break }
            $parents = ,([string]$parent.Current.AutomationId) + $parents
            if ([Windows.Automation.Automation]::Compare($parent,$window)) { break }
            $parent = $walker.GetParent($parent); $depth++
        }
        if ($depth -ge 16) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: hierarchy bound exceeded' }
        if ($contract.hierarchy.Count -gt 1) {
            $required = @($contract.hierarchy | Select-Object -SkipLast 1)
            if ($parents.Count -ne $required.Count) { $rejection='HIERARCHY_CONFLICT: ancestor count'; continue }
            $conflict = $false
            for ($h=0; $h -lt $required.Count; $h++) {
                if ($parents[$h] -cne $required[$h] -and $parents[$h] -cne ($required[0..$h] -join '.')) { $conflict = $true }
            }
            if ($conflict) { $rejection='HIERARCHY_CONFLICT: ancestor identity'; continue }
        }
        $rid = @($candidate.GetRuntimeId() | ForEach-Object { [string]$_ }) -join '.'
        if ($reviewed.runtime_id -and $rid -cne $reviewed.runtime_id) { Stop-DnaCheck 'STALE_IDENTITY: RuntimeId changed' }
        if ($reviewed.process_id -and $reviewed.process_id -ne $c.ProcessId) { Stop-DnaCheck 'PROCESS_MISMATCH: reviewed owner' }
        if ($reviewed.control_type -and $reviewed.control_type -cne $c.ControlType.ProgrammaticName) { Stop-DnaCheck 'STALE_IDENTITY: control role changed' }
        if ($reviewed.parent_automation_id -and (!$parents.Count -or $parents[-1] -cne $reviewed.parent_automation_id)) { Stop-DnaCheck 'HIERARCHY_CONFLICT: reviewed parent changed' }
        if ($reviewed.hierarchy.Count -gt 1) {
            $approvedParents = @($reviewed.hierarchy | Select-Object -SkipLast 1 | ForEach-Object { [string]$_.automation_id })
            if (($approvedParents -join "`n") -cne ($parents -join "`n")) { Stop-DnaCheck 'HIERARCHY_CONFLICT: reviewed ancestry changed' }
        }
        if ($reviewed.window.automation_id -and $reviewed.window.automation_id -cne $window.Current.AutomationId) { Stop-DnaCheck 'WINDOW_MISMATCH: reviewed window changed' }
        $items += $candidate
    }
    if (!$items.Count) { Stop-DnaCheck $rejection }
    if ($items.Count -ne 1) { Stop-DnaCheck 'AMBIGUOUS: multiple identity candidates' }
    Test-DnaControl $items $kind $proc.Id
    $resolved = $items[0]
    $rid = @($resolved.GetRuntimeId() | ForEach-Object { [string]$_ }) -join '.'
    if ($script:resolutions.ContainsKey([string]$key) -and $script:resolutions[[string]$key].runtime_id -cne $rid) { Stop-DnaCheck 'STALE_IDENTITY: resolved control recreated' }
    $script:resolutions[[string]$key] = @{status='RESOLVED'; static_id=$key; automation_id=$resolved.Current.AutomationId; runtime_id=$rid; process_id=$proc.Id; window_handle=$request.handle; candidate_count=1}
    return $items[0]
}
function Read-DnaText($item) {
    if ($item.Current.ControlType -eq [Windows.Automation.ControlType]::Edit) {
        return (Get-DnaPattern $item ([Windows.Automation.ValuePattern]::Pattern) Value).Current.Value
    }
    $script:failure = "$scope - cannot read accessible name"
    return $item.Current.Name
}

function Get-DnaSample($phase) {
    $values=@()
    foreach ($key in $request.outputs) {
        $scope='Observation'
        $current=Find-DnaControl $key $textTypes
        $value=[string](Read-DnaText $current)
        if ($value.Length -gt 512) { Stop-DnaCheck 'Observation exceeds value bound' }
        $resolved=$resolutions[[string]$key]
        $values += @{target=$key; property='text'; value=$value; runtime_id=$resolved.runtime_id; automation_id=$resolved.automation_id; process_id=$proc.Id; window_handle=$request.handle}
    }
    return @{phase=$phase; at_ms=$clock.ElapsedMilliseconds; read_success=$true; values=@($values)}
}

function Get-DnaState($conditions) {
    if ($conditions.Count -gt 8) { Stop-DnaCheck 'State condition limit exceeded' }
    $values=@()
    foreach ($condition in $conditions) {
        $kind=@([Windows.Automation.ControlType]::Text,[Windows.Automation.ControlType]::Edit)
        if ($condition.property -eq 'enabled') { $kind += [Windows.Automation.ControlType]::Button }
        elseif ($condition.property -ne 'text') { Stop-DnaCheck 'Unsupported state property' }
        $element=Find-DnaControl $condition.target $kind
        $value=if ($condition.property -eq 'enabled') { [bool]$element.Current.IsEnabled } else { [string](Read-DnaText $element) }
        $values += @{target=$condition.target; property=$condition.property; value=$value; runtime=$resolutions[[string]$condition.target]}
    }
    return @{identity=@{pid=$proc.Id; path=$proc.Path; stamp=$stamp; handle=$handle.ToInt64(); module=$family; major=$major}; values=@($values); complete=$true; provenance='runtime_uia'}
}
function Test-DnaState($conditions) {
    $snapshot=Get-DnaState $conditions
    $script:stateBaseline=$snapshot
    for ($i=0; $i -lt $conditions.Count; $i++) {
        $condition=$conditions[$i]; $value=$snapshot.values[$i].value
        $ok=switch ($condition.operator) {
            equals { $value -ceq $condition.value }
            not_equals { $value -cne $condition.value }
            empty { $value -ceq '' }
            nonempty { [string]$value -cne '' }
            default { $false }
        }
        if (!$ok) { Stop-DnaCheck 'STATE_CHANGED: required precondition not satisfied' }
    }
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
    if ($request.stateOnly) { Finish-DnaObservation STATE (Get-DnaState $request.stateConditions) }
    if ($request.steps.Count -lt 1 -or $request.steps.Count -gt 8 -or $request.outputs.Count -lt 1 -or $request.outputs.Count -gt 8) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: malformed operation bounds' }
    foreach ($entry in $request.controls.PSObject.Properties) {
        if (!$entry.Name -or $entry.Name.Length -gt 512 -or $entry.Value.static_id -cne $entry.Name -or $entry.Value.hierarchy.Count -gt 16) { Stop-DnaCheck 'INCOMPLETE_EVIDENCE: malformed identity contract' }
    }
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
    if (!$request.resolveOnly) { $samples += Get-DnaSample initial }
    foreach ($action in $actions) {
        if ($request.resolveOnly -eq $true) { continue }
        $scope = $action.scope
        $current = Find-DnaControl $action.step.target $action.kind
        $failure = "$scope - cannot verify control identity"
        if (![Windows.Automation.Automation]::Compare($current,$action.element) -or $proc.HasExited) { Stop-DnaCheck 'Control changed or process exited' }
        $current = Find-DnaControl $action.step.target $action.kind
        $action.operation = Get-DnaPattern $current $(if ($action.step.action -eq 'click') { [Windows.Automation.InvokePattern]::Pattern } else { [Windows.Automation.ValuePattern]::Pattern }) $(if ($action.step.action -eq 'click') { 'Invoke' } else { 'Value' })
        if ($action.step.action -eq 'set_text' -and $action.operation.Current.IsReadOnly) { Stop-DnaCheck 'Read-only input' }
        if (!$dispatchCount -and $request.requiredState) { Test-DnaState $request.requiredState }
        $event = @{index=$actionEvidence.Count; target=$action.step.target; operation=$action.step.action; input_value=$action.step.value; validated=$true; attempted=$true; returned=$false; start_ms=$clock.ElapsedMilliseconds; end_ms=$null; runtime=$resolutions[[string]$action.step.target]}
        $actionEvidence += $event
        $dispatched = $true
        $dispatchCount++
        if ($action.step.action -eq 'click') { $action.operation.Invoke() }
        else {
            $action.operation.SetValue([string]$action.step.value)
            if ($action.operation.Current.Value -cne $action.step.value) { throw 'Input not confirmed' }
        }
        $event.returned=$true
        $event.end_ms=$clock.ElapsedMilliseconds
    }
    $previous = $null
    if ($request.resolveOnly -eq $true) { Finish-DnaObservation RESOLVED @{targets=$resolutions; dispatched=$false; dispatch_count=0} }
    $deadline = $clock.ElapsedMilliseconds + 1800
    $stableCount = 0
    $previous = $null
    for ($i=0; $i -lt 12 -and $clock.ElapsedMilliseconds -lt $deadline; $i++) {
        Start-Sleep -Milliseconds 150
        $sample = Get-DnaSample final
        $samples += $sample
        $serialized = @($sample.values | ForEach-Object { $_.value }) | ConvertTo-Json -Compress
        if ($null -ne $previous -and $serialized -ceq $previous) { $stableCount++ } else { $stableCount=1 }
        $initialValues = @($samples[0].values | ForEach-Object { $_.value }) | ConvertTo-Json -Compress
        if ($stableCount -ge 3 -and $serialized -cne $initialValues) { Finish-DnaObservation OBSERVED @($sample.values | ForEach-Object { $_.value }) }
        $previous=$serialized
    }
    if ($stableCount -ge 3) { Finish-DnaObservation OBSERVED @($sample.values | ForEach-Object { $_.value }) }
    Finish-DnaObservation UNKNOWN_OUTCOME 'Observation deadline expired without stable evidence'

} catch {
    if ($actionEvidence.Count -and !$actionEvidence[-1].returned) { $actionEvidence[-1].error='Native operation did not complete'; $actionEvidence[-1].end_ms=$clock.ElapsedMilliseconds }
    if ($dispatched) { Finish-DnaObservation UNKNOWN_OUTCOME "Observation lost after dispatch; attempted actions: $dispatchCount" }
    Finish-DnaObservation BLOCKED $failure
}
