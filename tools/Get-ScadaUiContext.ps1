param([string]$OutPath)
# Metadata only: no clicks, foreground changes, SCADA starts or OPC activation.
$ErrorActionPreference='Stop'
$interopSource=@'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class CodexScadaUiContextV3 {
  public delegate bool EnumProc(IntPtr hwnd, IntPtr data);
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int Left, Top, Right, Bottom; }
  [StructLayout(LayoutKind.Sequential)] struct Point { public int X, Y; }
  [StructLayout(LayoutKind.Sequential)] struct MonitorInfo {
    public uint Size;
    public Rect Bounds, Work;
    public uint Flags;
  }
  [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr hwnd, ref Point point);
  [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);
  [DllImport("user32.dll", ExactSpelling=true)] static extern bool GetMonitorInfoW(IntPtr monitor, ref MonitorInfo info);
  [DllImport("user32.dll")] static extern IntPtr GetThreadDpiAwarenessContext();
  [DllImport("user32.dll")] static extern IntPtr GetWindowDpiAwarenessContext(IntPtr hwnd);
  [DllImport("user32.dll")] static extern int GetAwarenessFromDpiAwarenessContext(IntPtr context);

  // Screen coordinates in the probe's DPI context. Never infer the client origin
  // from the frame or silently assume the primary monitor starts at this window.
  public sealed class Viewport {
    public Rect? clientOnScreen, monitorOnScreen, workOnScreen;
    public bool? primary;
    public int? windowAwareness, probeAwareness;
  }
  public static Viewport Measure(IntPtr hwnd, bool hasClient, Rect client) {
    Viewport view = new Viewport();
    if (hasClient) {
      Point a = new Point { X=client.Left, Y=client.Top };
      Point b = new Point { X=client.Right, Y=client.Bottom };
      if (ClientToScreen(hwnd,ref a) && ClientToScreen(hwnd,ref b))
        view.clientOnScreen = new Rect { Left=a.X, Top=a.Y, Right=b.X, Bottom=b.Y };
    }
    IntPtr monitor = MonitorFromWindow(hwnd,0);
    MonitorInfo info = new MonitorInfo { Size=(uint)Marshal.SizeOf(typeof(MonitorInfo)) };
    if (monitor!=IntPtr.Zero && GetMonitorInfoW(monitor,ref info)) {
      view.monitorOnScreen=info.Bounds;
      view.workOnScreen=info.Work;
      view.primary=(info.Flags & 1)!=0;
    }
    try {
      view.probeAwareness=GetAwarenessFromDpiAwarenessContext(GetThreadDpiAwarenessContext());
      view.windowAwareness=GetAwarenessFromDpiAwarenessContext(GetWindowDpiAwarenessContext(hwnd));
    } catch (EntryPointNotFoundException) { /* Older Windows versions. */ }
    return view;
  }
  [DllImport("user32.dll", SetLastError=true)] public static extern bool EnumWindows(EnumProc callback, IntPtr data);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern bool IsHungAppWindow(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hwnd, uint command);
  [DllImport("user32.dll")] public static extern IntPtr GetLastActivePopup(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out Rect rect);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int index);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hwnd, StringBuilder text, int count);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hwnd, StringBuilder text, int count);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr hwnd, out Rect rect);
  [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr hwnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern IntPtr GetProcessWindowStation();
  [DllImport("user32.dll")] public static extern IntPtr GetThreadDesktop(uint id);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
  [DllImport("user32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern bool GetUserObjectInformation(IntPtr obj, int index, StringBuilder text, uint bytes, out uint required);
  [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
  [DllImport("advapi32.dll", SetLastError=true)] static extern bool GetTokenInformation(IntPtr token, int kind, out int value, int bytes, out int returned);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
  public static string ObjectName(IntPtr obj) {
    StringBuilder b=new StringBuilder(1024); uint needed;
    return obj!=IntPtr.Zero && GetUserObjectInformation(obj,2,b,2048,out needed) ? b.ToString() : null;
  }
  public static bool? Elevated(uint pid) {
    IntPtr p=OpenProcess(0x1000,false,pid), t=IntPtr.Zero;
    if(p==IntPtr.Zero) return null;
    try {
      if(!OpenProcessToken(p,8,out t)) return null;
      int value,returned;
      return GetTokenInformation(t,20,out value,4,out returned) ? (bool?)(value!=0) : null;
    } finally { if(t!=IntPtr.Zero) CloseHandle(t); CloseHandle(p); }
  }
}
'@

function Get-UiHash([string]$Text) {
 $hash=[Security.Cryptography.SHA256]::Create()
 try { return ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-','').ToLowerInvariant() }
 finally {$hash.Dispose()}
}

function Get-UiProjectName([string]$Title) {
 # Only reviewed project prefixes; never export arbitrary window text.
 # An owner-drawn Editor header can be absent from GetWindowText entirely.
 return [regex]::Match($Title,'\b(?:codex_diag_|oshsky_)[A-Za-z0-9_-]{1,100}\b').Value
}

function Get-UiComRegistration([string]$ProgId,[Microsoft.Win32.RegistryView]$View) {
 $root=$null;$key=$null;$class=$null;$inproc=$null;$local=$null
 $row=[ordered]@{progId=$ProgId;view=[string]$View;registered=$false;inProcessServer=$false;inProcessFileExists=$false;localServer=$false;readSucceeded=$false}
 try {
  $root=[Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::ClassesRoot,$View)
  $key=$root.OpenSubKey($ProgId+'\CLSID',$false)
  if($null -ne $key) {
   $clsid=[string]$key.GetValue('')
   $guid=[Guid]::Empty
   if([Guid]::TryParse($clsid,[ref]$guid)) {
    $row.registered=$true
    $class=$root.OpenSubKey('CLSID\'+$clsid,$false)
    if($null -ne $class) {
     $inproc=$class.OpenSubKey('InprocServer32',$false);$local=$class.OpenSubKey('LocalServer32',$false)
     if($null -ne $inproc) {
      $value=[string]$inproc.GetValue('')
      $row.inProcessServer=-not [string]::IsNullOrWhiteSpace($value)
      if($row.inProcessServer){$row.inProcessFileExists=[IO.File]::Exists([Environment]::ExpandEnvironmentVariables($value).Trim('"'))}
     }
     $row.localServer=$null -ne $local -and -not [string]::IsNullOrWhiteSpace([string]$local.GetValue(''))
    }
   }
  }
  $row.readSucceeded=$true
 } catch { $row.readSucceeded=$false }
 finally {foreach($item in @($local,$inproc,$class,$key,$root)){if($null -ne $item){$item.Dispose()}}}
 return [pscustomobject]$row
}

$result=[ordered]@{
 schemaVersion=1;measuredAtUTC=[DateTime]::UtcNow.ToString('o')
 platformSupported=([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT)
 status='unsupported-platform';powerShellVersion=$PSVersionTable.PSVersion.ToString()
 languageMode=[string]$ExecutionContext.SessionState.LanguageMode
 is64BitProcess=[Environment]::Is64BitProcess
 userInteractive=[Environment]::UserInteractive
 caller=$null;processes=@();windows=@();comRegistration=@();virtualScreen=$null
 fullWindowTitlesExported=$false;windowActionsInvoked=0;equipmentCommands=0;opcObjectsCreated=0
 projectNameEvidence='window-title-text-only';activeProjectEstablished=$false
}
if($result.platformSupported) {
 # A previous probe may have loaded an older type in this PowerShell session.
 if(-not ('CodexScadaUiContextV3' -as [type])){Add-Type -TypeDefinition $interopSource}
 $caller=[Diagnostics.Process]::GetCurrentProcess()
 $result.virtualScreen=[ordered]@{left=[CodexScadaUiContextV3]::GetSystemMetrics(76);top=[CodexScadaUiContextV3]::GetSystemMetrics(77);width=[CodexScadaUiContextV3]::GetSystemMetrics(78);height=[CodexScadaUiContextV3]::GetSystemMetrics(79)}
 $station=[CodexScadaUiContextV3]::ObjectName([CodexScadaUiContextV3]::GetProcessWindowStation())
 $desktop=[CodexScadaUiContextV3]::ObjectName([CodexScadaUiContextV3]::GetThreadDesktop([CodexScadaUiContextV3]::GetCurrentThreadId()))
 $result.caller=[ordered]@{processId=$PID;sessionId=$caller.SessionId;elevated=[CodexScadaUiContextV3]::Elevated([uint32]$PID);windowStation=$station;desktop=$desktop;activeConsoleSessionId=[CodexScadaUiContextV3]::WTSGetActiveConsoleSessionId()}
 $processRows=[Collections.Generic.List[object]]::new();$processById=@{}
 foreach($process in @(Get-Process | Where-Object {$_.ProcessName -match '^(Server|Client|Editor|modbusopcserver|MasterOPC)$'})) {
  $session=$null;$hasMain=$null
  try{$process.Refresh();$session=$process.SessionId;$hasMain=$process.MainWindowHandle -ne [IntPtr]::Zero}catch{}
  $row=[pscustomobject]@{name=$process.ProcessName;id=$process.Id;sessionId=$session;sameSessionAsCaller=($null -ne $session -and $session -eq $caller.SessionId);elevated=[CodexScadaUiContextV3]::Elevated([uint32]$process.Id);hasMainWindow=$hasMain}
  $processRows.Add($row);$processById[[int]$process.Id]=$row
 }
 $windowRows=[Collections.Generic.List[object]]::new();$enumState=@{seen=0;errors=0}
 $foreground=[CodexScadaUiContextV3]::GetForegroundWindow()
 $callback=[CodexScadaUiContextV3+EnumProc]{param([IntPtr]$Window,[IntPtr]$Unused)
  $enumState.seen++
  try {
   [uint32]$owner=0;[void][CodexScadaUiContextV3]::GetWindowThreadProcessId($Window,[ref]$owner)
   if($processById.ContainsKey([int]$owner)) {
    $text=[Text.StringBuilder]::new(2048);$className=[Text.StringBuilder]::new(256)
    [void][CodexScadaUiContextV3]::GetWindowText($Window,$text,$text.Capacity)
    [void][CodexScadaUiContextV3]::GetClassName($Window,$className,$className.Capacity)
    $title=$text.ToString();$project=Get-UiProjectName $title
    $rect=[CodexScadaUiContextV3+Rect]::new();$hasRect=[CodexScadaUiContextV3]::GetClientRect($Window,[ref]$rect)
    $outer=[CodexScadaUiContextV3+Rect]::new();$hasOuter=[CodexScadaUiContextV3]::GetWindowRect($Window,[ref]$outer)
    $bounds=$null
    if($hasOuter){$bounds=[ordered]@{left=$outer.Left;top=$outer.Top;right=$outer.Right;bottom=$outer.Bottom}}
    $ownerWindow=[CodexScadaUiContextV3]::GetWindow($Window,4)
    $popup=[CodexScadaUiContextV3]::GetLastActivePopup($Window)
    $ownerHandle=$null;$popupHandle=$null
    if($ownerWindow -ne [IntPtr]::Zero){$ownerHandle='0x{0:X}' -f $ownerWindow.ToInt64()}
    if($popup -ne [IntPtr]::Zero){$popupHandle='0x{0:X}' -f $popup.ToInt64()}
    $dpi=$null;try{$dpi=[CodexScadaUiContextV3]::GetDpiForWindow($Window)}catch{}
    $viewport=$null
    if($processById[[int]$owner].name -eq 'Client') {
     $viewport=[CodexScadaUiContextV3]::Measure($Window,$hasRect,$rect)
    }
    $windowRows.Add([pscustomobject]@{
     processId=$owner;processName=$processById[[int]$owner].name;handle=('0x{0:X}' -f $Window.ToInt64())
     visible=[CodexScadaUiContextV3]::IsWindowVisible($Window);enabled=[CodexScadaUiContextV3]::IsWindowEnabled($Window)
     minimized=[CodexScadaUiContextV3]::IsIconic($Window);appearsHung=[CodexScadaUiContextV3]::IsHungAppWindow($Window)
     ownerHandle=$ownerHandle;lastActivePopupHandle=$popupHandle;outerRect=$bounds;foreground=($Window -eq $foreground)
     className=$className.ToString();titlePresent=($title.Length -gt 0);titleSHA256=(Get-UiHash $title);projectName=$project
     clientRectRead=$hasRect;clientWidth=($rect.Right-$rect.Left);clientHeight=($rect.Bottom-$rect.Top);dpi=$dpi
     viewport=$viewport
    })
   }
  } catch { $enumState.errors++ }
  return $true
 }
 $result.enumWindowsSucceeded=[CodexScadaUiContextV3]::EnumWindows($callback,[IntPtr]::Zero)
 $result.enumWindowsError=0
 if(-not $result.enumWindowsSucceeded){$result.enumWindowsError=[Runtime.InteropServices.Marshal]::GetLastWin32Error()}
 [GC]::KeepAlive($callback)
 $result.enumeratedWindowCount=$enumState.seen;$result.windowReadErrors=$enumState.errors
 $result.processes=$processRows.ToArray();$result.windows=$windowRows.ToArray()
 $registrations=[Collections.Generic.List[object]]::new()
 $views=@([Microsoft.Win32.RegistryView]::Registry32)
 if([Environment]::Is64BitOperatingSystem){$views+=@([Microsoft.Win32.RegistryView]::Registry64)}
 foreach($view in $views){foreach($name in @('OPC.Automation.1','OPC.Automation','InSAT.ModbusOPCServer.DA')){$registrations.Add((Get-UiComRegistration $name $view))}}
 $result.comRegistration=$registrations.ToArray();$result.status='measured'
}
$json=$result|ConvertTo-Json -Depth 7
if($OutPath) {
 # Never overwrite a report; output contains no arbitrary window titles or DLL paths.
 $stream=[IO.File]::Open([IO.Path]::GetFullPath($OutPath),[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
 $writer=[IO.StreamWriter]::new($stream,[Text.UTF8Encoding]::new($false))
 try{$writer.WriteLine($json)}finally{$writer.Dispose();$stream.Dispose()}
}
Write-Output $json
