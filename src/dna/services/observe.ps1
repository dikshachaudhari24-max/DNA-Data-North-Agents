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
    if ($info.ProcessId -ne $proc.Id -or $info.ControlType -ne $kind -or
        !$info.IsEnabled -or $info.IsOffscreen -or $info.IsPassword) {
        throw 'Unexpected control type, ownership or visibility'
    }
    return $item
}
try {
    $proc = Get-Process -Id $request.pid
    $stamp = $proc.StartTime.ToUniversalTime().Ticks.ToString()
    $handle = $proc.MainWindowHandle
    if (!$proc.Path -or !$handle.ToInt64()) { Finish-DnaObservation BLOCKED 'No accessible main window' }
    if (!$request.stamp) {
        $module = @($proc.Modules | Where-Object { $_.ModuleName -match '^Qt[56]Widgets[d]?\.dll$' })
        if ($module.Count -ne 1) { Finish-DnaObservation BLOCKED 'Cannot verify loaded Qt Widgets runtime' }
        Finish-DnaObservation READY @{stamp=$stamp; path=$proc.Path; qt=$module[0].FileVersionInfo.FileVersion}
    }
    if ($stamp -ne $request.stamp -or $proc.Path -ne $request.path) {
        Finish-DnaObservation BLOCKED 'Application identity changed'
    }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $window = [Windows.Automation.AutomationElement]::FromHandle($handle)
    if ($window.Current.ProcessId -ne $proc.Id) { throw 'Owner changed' }
    $button = Find-DnaControl $request.button ([Windows.Automation.ControlType]::Button)
    $label = Find-DnaControl $request.label ([Windows.Automation.ControlType]::Text)
    $invoke = $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern)
    $before = $label.Current.Name
    if ($proc.HasExited) { throw 'Process exited' }
    $dispatched = $true
    $invoke.Invoke()
    $previous = $before
    for ($i = 0; $i -lt 12; $i++) {
        Start-Sleep -Milliseconds 150
        $current = Find-DnaControl $request.label ([Windows.Automation.ControlType]::Text)
        if (![Windows.Automation.Automation]::Compare($current, $label)) { throw 'Output replaced' }
        $value = $current.Current.Name
        if ($value -and $value.Length -le 512 -and $value -cne $before -and
            $value -ceq $previous -and !$proc.HasExited) {
            Finish-DnaObservation OBSERVED $value
        }
        $previous = $value
    }
    Finish-DnaObservation UNKNOWN_OUTCOME 'No stable text change after invocation'
} catch {
    if ($dispatched) { Finish-DnaObservation UNKNOWN_OUTCOME 'Observation lost after dispatch' }
    Finish-DnaObservation BLOCKED 'Check PID, accessibility, unique visible Button/Text AutomationIds and Invoke support'
}
