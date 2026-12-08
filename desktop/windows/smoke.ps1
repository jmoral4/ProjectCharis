# Run from Windows PowerShell with an interactive desktop. Use only the app we launch.
param([string]$Endpoint, [string]$Model, [switch]$ConfirmIdle)
$ErrorActionPreference = 'Stop'
if (($Endpoint -or $Model) -and (!$ConfirmIdle -or !$Endpoint -or !$Model)) {
    throw 'Live mode requires -Endpoint, -Model and -ConfirmIdle'
}
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$exe = Join-Path $PSScriptRoot 'bin\Debug\net10.0-windows\Charis.exe'
$state = Join-Path ([IO.Path]::GetTempPath()) ("charis-smoke-" + [guid]::NewGuid())
$prior = $env:CHARIS_DESKTOP_STATE
$env:CHARIS_DESKTOP_STATE = $state
function Wait-For($condition, $description, $timeout = 18) {
    $end = [DateTime]::UtcNow.AddSeconds($timeout)
    do {
        Start-Sleep -Milliseconds 100
        if (& $condition) { return }
    } while ([DateTime]::UtcNow -lt $end)
    throw "Timeout waiting for $description"
}
function Control($name) {
    $property = [Windows.Automation.AutomationElement]::AutomationIdProperty
    $filter = [Windows.Automation.PropertyCondition]::new($property, $name)
    $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $filter)
}
function Click($name) {
    Wait-For { (Control $name).Current.IsEnabled } "$name enabled"
    (Control $name).GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Choose($name, $label) {
    $combo = Control $name
    $expand = $combo.GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern)
    $expand.Expand()
    $choices = $combo.FindAll([Windows.Automation.TreeScope]::Descendants,
        [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
        [Windows.Automation.ControlType]::ListItem))
    $matches = @($choices | Where-Object { $_.Current.Name -eq $label -or
        ($name -eq 'Provider' -and $_.Current.Name.Contains($label) -and $_.Current.Name.Contains('Local inference')) })
    if ($matches.Count -ne 1) { throw "Expected exactly one matching item in $name" }
    $matches[0].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
    $expand.Collapse()
}
function Type-Message($text) {
    (Control 'Prompt').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue($text)
}
function Open-App {
    $script:app = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden
    Wait-For { $app.Refresh(); $app.MainWindowHandle -ne 0 } 'WPF window'
    $script:window = [Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
    Wait-For { (Control 'Connection').Current.Name -like '*connected' -and (Control 'Send').Current.IsEnabled } 'Core ready'
}
function Close-App {
    if ($app -and !$app.HasExited) {
        [void]$app.CloseMainWindow()
        if (!$app.WaitForExit(100000)) { throw 'Charis did not close' }
    }
}
try {
    Open-App
    if (!$Model) {
        Type-Message 'First synthetic chat'
        Click 'Send'
        Wait-For { (Control 'Subtitle').Current.Name -like '*running*' } 'running chat'
        Type-Message 'Queued follow-up'
        Click 'Send'
        Wait-For { (Control 'Subtitle').Current.Name -like '*1 queued*' } 'queue'
        Click 'NewChat'
        Wait-For { (Control 'Heading').Current.Name -eq 'New chat' } 'new chat'
        Type-Message 'Second synthetic chat'
        Click 'Send'
        Wait-For { (Control 'Heading').Current.Name -eq 'Second synthetic chat' } 'second chat'
        [void]$app.CloseMainWindow()
        Wait-For { $app.Refresh(); $app.MainWindowHandle -eq 0 } 'view detached'
        $second = Start-Process -FilePath $exe -PassThru -WindowStyle Hidden
        if (!$second.WaitForExit(6000)) { throw 'Second launch failed to reattach' }
        Wait-For { $app.Refresh(); $app.MainWindowHandle -ne 0 } 'running view restored'
        $window = [Windows.Automation.AutomationElement]::FromHandle($app.MainWindowHandle)
        Wait-For { (Control 'Heading').Current.Name -eq 'Second synthetic chat' } 'same active chat'
        Close-App
        Wait-For {
            try {
                $lock = [IO.File]::Open((Join-Path $state 'core.lock'), 'Open', 'ReadWrite', 'None')
                $lock.Dispose()
                return $true
            } catch { return $false }
        } 'Core to finish detached work'
        Open-App
        $items = (Control 'Chats').FindAll([Windows.Automation.TreeScope]::Children,
            [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
            [Windows.Automation.ControlType]::ListItem))
        if ($items.Count -ne 2) { throw 'Missing saved chats' }
        $items[1].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
        Wait-For { (Control 'Heading').Current.Name -eq 'First synthetic chat' -and
            (Control 'Subtitle').Current.Name -like '*waiting*' } 'restored first chat'
        Wait-For { (Control 'Scroll').FindAll([Windows.Automation.TreeScope]::Descendants,
            [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
            [Windows.Automation.ControlType]::Edit)).Count -eq 4 } 'restored transcript controls'
        $texts = (Control 'Scroll').FindAll([Windows.Automation.TreeScope]::Descendants,
            [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
            [Windows.Automation.ControlType]::Edit))
        $lines = @($texts | ForEach-Object { $_.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value })
        if ($lines.Count -ne 4 -or $lines[2] -ne 'Queued follow-up' -or $lines[3] -notlike 'Scripted provider*') {
            throw 'Unexpected restored transcript'
        }
        'PASS: native launch, two chats, queued turn, reactivation, detached completion, restart and transcript'
        Click 'NewChat'
        Wait-For { (Control 'Heading').Current.Name -eq 'New chat' } 'new example'
        Click 'Mode'
        Choose 'Examples' 'Delegated cache review'
        Click 'CreateDemo'
        Wait-For { (Control 'Send').Current.Name -eq 'Run' } 'ready parent'
        Click 'ReviewButton'
        Click 'SaveReviewer'
        Click 'Send'
        Wait-For { (Control 'ReviewButton').Current.Name -eq 'Review result' -and
            (Control 'Subtitle').Current.Name -like '*waiting*' } 'completed reviewer and synthesis'
        Click 'ReviewButton'
        Click 'InspectChild'
        Wait-For { (Control 'ReviewButton').Current.Name -eq 'Back to parent' } 'child transcript'
        Click 'ReviewButton'
        Wait-For { (Control 'ReviewButton').Current.Name -eq 'Review result' } 'parent transcript'
        'PASS: bundled review grant, delegated run, synthesis, child inspection and parent navigation'
    } else {
        Click 'ModelButton'
        Wait-For { (Control 'Location').Current.IsEnabled } 'local model dialog'
        (Control 'Location').GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue($Endpoint)
        Click 'Browse'
        Wait-For { (Control 'Apply').Current.IsEnabled -or (Control 'Feedback').Current.Name } 'model list'
        if (!(Control 'Apply').Current.IsEnabled) { throw (Control 'Feedback').Current.Name }
        Choose 'Models' $Model
        Click 'Apply'
        Wait-For { (Control 'Provider').Current.IsEnabled } 'saved model'
        Choose 'Provider' $Model
        Wait-For { (Control 'Examples').Current.IsEnabled } 'bundled model prompts'
        Choose 'Examples' 'Storage comparison'
        Click 'Send'
        Wait-For { (Control 'Subtitle').Current.Name -match 'waiting|paused' } 'model completion' 100
        $status = (Control 'Subtitle').Current.Name
        if (!$status.Contains($Model) -or !$status.Contains('waiting')) { throw 'No accepted model result' }
        $answers = (Control 'Scroll').FindAll([Windows.Automation.TreeScope]::Descendants,
            [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
            [Windows.Automation.ControlType]::Edit))
        if ($answers.Count -ne 2) { throw 'Expected one objective and one final answer' }
        $answer = $answers[1].GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
        if (!$answer.Trim() -or $answer -like 'Scripted provider*') { throw 'Missing inference answer' }
        "PASS: WPF local setup, model selection and answer ($($answer.Length) characters)"
    }
} finally {
    $env:CHARIS_DESKTOP_STATE = $prior
    Close-App
    if ((Split-Path $state -Parent) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
        (Split-Path $state -Leaf) -match '^charis-smoke-[a-f0-9-]+$' -and (Test-Path -LiteralPath $state)) {
        Remove-Item -LiteralPath $state -Recurse -Force
    }
}
