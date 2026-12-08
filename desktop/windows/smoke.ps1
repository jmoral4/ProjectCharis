# Run from Windows PowerShell with an interactive desktop. Use only the app we launch.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$exe = Join-Path $PSScriptRoot 'bin\Debug\net10.0-windows\Charis.exe'
$state = Join-Path ([IO.Path]::GetTempPath()) ("charis-smoke-" + [guid]::NewGuid())
$prior = $env:CHARIS_DESKTOP_STATE
$env:CHARIS_DESKTOP_STATE = $state
function Wait-For($condition, $description) {
    $end = [DateTime]::UtcNow.AddSeconds(18)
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
        if (!$app.WaitForExit(5000)) { throw 'Charis did not close' }
    }
}
try {
    Open-App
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
    $texts = (Control 'Scroll').FindAll([Windows.Automation.TreeScope]::Descendants,
        [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,
        [Windows.Automation.ControlType]::Edit))
    $lines = @($texts | ForEach-Object { $_.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value })
    if ($lines.Count -ne 4 -or $lines[2] -ne 'Queued follow-up' -or $lines[3] -notlike 'Scripted provider*') {
        throw 'Unexpected restored transcript'
    }
    'PASS: native launch, two chats, queued turn, detached completion, restart and transcript'
} finally {
    $env:CHARIS_DESKTOP_STATE = $prior
    Close-App
    if ((Split-Path $state -Parent) -eq [IO.Path]::GetTempPath().TrimEnd('\') -and
        (Split-Path $state -Leaf) -match '^charis-smoke-[a-f0-9-]+$' -and (Test-Path -LiteralPath $state)) {
        Remove-Item -LiteralPath $state -Recurse -Force
    }
}
