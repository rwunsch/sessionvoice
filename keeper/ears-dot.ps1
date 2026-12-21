# ears-dot for Windows: a small dot on the screen that shows what the ears are doing.
#
#   powershell -STA -File ears-dot.ps1 POSITION_FILE    one word a line on stdin:
#                                                       off | listening | hearing | speaking
#
# The twin of ears-dot.swift: same words, colors and sizes. Top right until it is dragged; where
# it was dropped is kept in POSITION_FILE. It takes no focus, stays on top, and quits at end of
# file. Run by ears_dot.py, on Windows and from WSL. Nothing to install: WPF is part of Windows.
param([Parameter(Mandatory = $true)][string]$PositionFile)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
$side = 30

$window = New-Object Windows.Window -Property @{
    Title = 'Ears'; Width = $side; Height = $side; WindowStyle = 'None'; ResizeMode = 'NoResize'
    AllowsTransparency = $true; Background = [Windows.Media.Brushes]::Transparent
    Topmost = $true; ShowInTaskbar = $false; ShowActivated = $false; WindowStartupLocation = 'Manual'
}
$dot = New-Object Windows.Shapes.Ellipse -Property @{
    HorizontalAlignment = 'Center'; VerticalAlignment = 'Center'; StrokeThickness = 1.5
    Stroke = New-Object Windows.Media.SolidColorBrush ([Windows.Media.Color]::FromArgb(179, 255, 255, 255))
}
# A pixel with no paint lets the click through, so the whole square is painted, almost clear.
$grip = New-Object Windows.Controls.Grid -Property @{
    Background = New-Object Windows.Media.SolidColorBrush ([Windows.Media.Color]::FromArgb(1, 0, 0, 0))
}
[void]$grip.Children.Add($dot)
$window.Content = $grip

$looks = @{
    off       = @{ rgb = 142, 142, 147; alpha = 0.55; size = 14 }
    listening = @{ rgb = 52, 199, 89; alpha = 0.45; size = 14 }
    hearing   = @{ rgb = 52, 199, 89; alpha = 1.0; size = 22 }
    speaking  = @{ rgb = 0, 122, 255; alpha = 0.95; size = 18 }
}
function Show-Word([string]$word) {
    if (-not $looks.ContainsKey($word)) { $word = 'off' }
    $script:word = $word
    $look = $looks[$word]
    $dot.Width = $dot.Height = $look.size
    $dot.Fill = New-Object Windows.Media.SolidColorBrush ([Windows.Media.Color]::FromRgb($look.rgb[0], $look.rgb[1], $look.rgb[2]))
    $dot.Fill.Opacity = $look.alpha
    [Windows.Automation.AutomationProperties]::SetName($window, "Ears: $word")
    # only a blinking dot redraws by itself
    $timer.Interval = [TimeSpan]::FromMilliseconds($(if ($word -eq 'hearing') { 66 } else { 150 }))
}

function Set-Place {
    $left = [Windows.SystemParameters]::VirtualScreenLeft; $top = [Windows.SystemParameters]::VirtualScreenTop
    $right = $left + [Windows.SystemParameters]::VirtualScreenWidth; $bottom = $top + [Windows.SystemParameters]::VirtualScreenHeight
    try {
        $inv = [Globalization.CultureInfo]::InvariantCulture
        $xy = @([IO.File]::ReadAllText($PositionFile).Trim() -split '\s+' | ForEach-Object { [double]::Parse($_, $inv) })
        $cx = $xy[0] + $side / 2; $cy = $xy[1] + $side / 2
        if ($xy.Count -eq 2 -and $cx -ge $left -and $cx -lt $right -and $cy -ge $top -and $cy -lt $bottom) {
            $window.Left = $xy[0]; $window.Top = $xy[1]
            return
        }
    } catch { }   # no file yet, or not two numbers
    $area = [Windows.SystemParameters]::WorkArea
    $window.Left = $area.Right - $side - 12; $window.Top = $area.Top + 12
}

$window.Add_MouseLeftButtonDown({
    $window.DragMove()   # returns when the button is let go
    try {
        $inv = [Globalization.CultureInfo]::InvariantCulture
        [IO.File]::WriteAllText($PositionFile, $window.Left.ToString($inv) + ' ' + $window.Top.ToString($inv) + "`n")
    } catch { [Console]::Error.WriteLine("ears-dot: position not kept: $_") }
})
$window.Add_SourceInitialized({
    # Never the active window, not even while it is dragged, and not in Alt+Tab.
    try {
        Add-Type -Namespace Ears -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
[DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h, int i, int v);
'@
        $h = (New-Object Windows.Interop.WindowInteropHelper $window).Handle
        [void][Ears.Win]::SetWindowLong($h, -20, [Ears.Win]::GetWindowLong($h, -20) -bor 0x08000000 -bor 0x80)
    } catch { [Console]::Error.WriteLine("ears-dot: it may take the focus when clicked: $_") }
})

# Not [Console]::In: its ReadLineAsync blocks the window until a line comes.
$words = New-Object IO.StreamReader ([Console]::OpenStandardInput())
$script:next = $words.ReadLineAsync()
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Add_Tick({
    while ($script:next.IsCompleted) {
        if ($script:next.IsFaulted -or $null -eq $script:next.Result) { $timer.Stop(); $window.Close(); return }
        Show-Word $script:next.Result.Trim()
        $script:next = $words.ReadLineAsync()
    }
    if ($script:word -eq 'hearing') {
        $dot.Fill.Opacity = 0.6 + 0.4 * [Math]::Sin([Environment]::TickCount / 1000.0 * 7)
    }
})
Show-Word 'off'
Set-Place
$timer.Start()
[void]$window.ShowDialog()
