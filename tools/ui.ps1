# Малък помощник за управление на DTools (същия лаптоп): снимка, клик, клавиши.
#   ui.ps1 shot <файл>            ui.ps1 click X Y [double]      ui.ps1 keys "^s"      ui.ps1 activate
param([string]$cmd, [string]$a, [string]$b, [string]$c)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class U {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, IntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
}
"@
function Activate {
  $p = Get-Process | Where-Object { $_.MainWindowTitle -match 'Kinco DTools' } | Select-Object -First 1
  if ($p) { [U]::ShowWindow($p.MainWindowHandle, 3) | Out-Null; [U]::SetForegroundWindow($p.MainWindowHandle) | Out-Null; Start-Sleep -Milliseconds 400 }
}
switch ($cmd) {
  'activate' { Activate }
  'shot' {
    $bnd = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $bnd.Width, $bnd.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($bnd.Location, [System.Drawing.Point]::Empty, $bnd.Size)
    $bmp.Save($a, [System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
  }
  'click' {
    Activate
    [U]::SetCursorPos([int]$a, [int]$b) | Out-Null; Start-Sleep -Milliseconds 150
    $n = if ($c -eq 'double') { 2 } else { 1 }
    for ($i = 0; $i -lt $n; $i++) { [U]::mouse_event(2, 0, 0, 0, [IntPtr]::Zero); [U]::mouse_event(4, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 80 }
    Start-Sleep -Milliseconds 500
  }
  'rclick' {
    Activate
    [U]::SetCursorPos([int]$a, [int]$b) | Out-Null; Start-Sleep -Milliseconds 150
    [U]::mouse_event(8, 0, 0, 0, [IntPtr]::Zero); [U]::mouse_event(16, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 500
  }
  'drag' {
    Activate
    $p = $a.Split(','); $q = $b.Split(',')
    [U]::SetCursorPos([int]$p[0], [int]$p[1]) | Out-Null; Start-Sleep -Milliseconds 150
    [U]::mouse_event(2, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 150
    [U]::SetCursorPos([int]$q[0], [int]$q[1]) | Out-Null; Start-Sleep -Milliseconds 200
    [U]::mouse_event(4, 0, 0, 0, [IntPtr]::Zero); Start-Sleep -Milliseconds 500
  }
  'keys' { [System.Windows.Forms.SendKeys]::SendWait($a); Start-Sleep -Milliseconds 600 }
  'text' { Set-Clipboard -Value $a; [System.Windows.Forms.SendKeys]::SendWait('^v'); Start-Sleep -Milliseconds 400 }
}
