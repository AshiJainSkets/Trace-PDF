; Trace PDF installer (Inno Setup 6). Built by Build-Installer.ps1, which passes AppVersion and StageDir.
; Installs per user (no administrator rights needed) into %LOCALAPPDATA%\Programs\Trace PDF, so the app can write its storage folder.
#define AppName "Skets Trace PDF"
#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif
; Keep AppId and DefaultDirName: they make 2.0.0 (and later) update an installed 1.0.0 in its own folder, keeping its saved work.

[Setup]
AppId={{6F3A8D52-7B1E-4C0A-9E64-2D5B8F1C7A93}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=SKETS Studio
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=Skets Trace PDF Setup {#AppVersion}
SetupIconFile=TracePDF.ico
UninstallDisplayIcon={app}\TracePDF.ico
Compression=zip
SolidCompression=no
WizardStyle=modern
; Installer page art in the app's logo (drawn by make_icon.py); one file per display scaling, Inno picks the best fit.
WizardImageFile=art\wizard-164x314.bmp,art\wizard-192x386.bmp,art\wizard-246x459.bmp,art\wizard-273x556.bmp,art\wizard-328x604.bmp
WizardSmallImageFile=art\small-55x55.bmp,art\small-64x68.bmp,art\small-83x80.bmp,art\small-92x97.bmp,art\small-110x106.bmp
WizardImageStretch=no
WizardImageBackColor=$432a10
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "TracePDF.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\TracePDF.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\TracePDF.ico"; Tasks: desktopicon

[InstallDelete]
; shortcuts left by builds named "Trace PDF" (the app was renamed Skets Trace PDF; same AppId, so it upgrades in place)
Type: files; Name: "{autoprograms}\Trace PDF\Trace PDF.lnk"
Type: files; Name: "{autoprograms}\Trace PDF\Stop Trace PDF.lnk"
Type: dirifempty; Name: "{autoprograms}\Trace PDF"
Type: files; Name: "{autodesktop}\Trace PDF.lnk"

[Registry]
; "Open with > Trace PDF" for PDF files (per user, no admin rights). Windows keeps the user's default PDF viewer.
Root: HKCU; Subkey: "Software\Classes\TracePDF.pdf"; ValueType: string; ValueData: "PDF drawing (Skets Trace PDF)"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\TracePDF.pdf\DefaultIcon"; ValueType: string; ValueData: "{app}\TracePDF.ico"
Root: HKCU; Subkey: "Software\Classes\TracePDF.pdf\shell\open\command"; ValueType: string; ValueData: """{app}\python\pythonw.exe"" ""{app}\launcher.py"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "TracePDF.pdf"; ValueData: ""; Flags: uninsdeletevalue

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"""; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.py"" stop"; WorkingDir: "{app}"; Flags: runhidden; RunOnceId: "StopTracePDF"

[UninstallDelete]
; Files the app creates while running (uploads, results, database, logs, compiled caches) are removed with the program.
Type: filesandordirs; Name: "{app}"

[Code]
// Close a running copy of the app before files are replaced or removed. This also covers a copy that is still running
// in the background after its window closed (Windows' Restart Manager cannot close window-less processes, which left
// setup asking the user to close "Python"). Only processes started from this installation's own python folder are
// stopped; any other Python on the PC is left alone.
procedure CloseRunningApp(Dir: String);
var
  ResultCode: Integer;
  Folder: String;
begin
  Folder := AddBackslash(Dir) + 'python\';
  if FileExists(AddBackslash(Dir) + 'launcher.py') then
    Exec(Folder + 'python.exe', '"' + AddBackslash(Dir) + 'launcher.py" stop', Dir, SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Get-Process python,pythonw -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -like ''' + Folder + '*'' } | Stop-Process -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1000);  // let Windows release the files
end;

// Runs on the "Preparing to Install" step, before setup checks for files in use.
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CloseRunningApp(WizardDirValue);
  // A copy installed before the rename lives in "Trace PDF". If it keeps running, the new app's single-instance check
  // hands every launch to it and the user still sees the OLD version, so close that one too.
  if CompareText(RemoveBackslash(WizardDirValue), ExpandConstant('{localappdata}\Programs\Trace PDF')) <> 0 then
    CloseRunningApp(ExpandConstant('{localappdata}\Programs\Trace PDF'));
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  CloseRunningApp(ExpandConstant('{app}'));
  Result := True;
end;

procedure InitializeWizard();
begin
  WizardForm.WelcomeLabel2.Caption := 'Skets Trace PDF is a native Windows desktop app for drawing review: Review & Takeoff, Overlay Pages and Markup Comparison.' + #13#10 + #13#10 +
    'Everything it needs (Python and all libraries) is included - no internet connection or extra software is required.';
end;
