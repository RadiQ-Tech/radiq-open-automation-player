; RadiQ Player's Windows installer (Inno Setup 6). Built by tools/make_installer.py, which passes:
;   /DAppVersion=0.21.0  /DSource=<the package folder: RadiQ Player.exe, radiq-engine.exe, _internal, README.txt>
;   /DOutputDir=<folder>  /DOutputName=RadiQ-Player-0.21.0-windows-setup  /DIcon=<radiq.ico>
;
; Installed for the Windows user, without admin rights, in %LOCALAPPDATA%\Programs\RadiQ Player: the player
; updates itself in place (window/updater.py) and must be able to write its own folder, which Program Files
; would not allow. The station's data (%APPDATA%\RadiQ Player) is never touched, not even by the uninstaller.
; It writes no Run (start at logon) entries: Windows Defender took an unsigned setup doing that for malware
; (Behavior:Win32/Persistence.A!ml). The window points its own entry at the installed copy when it opens
; (radiq_player_window.follow_logon_entry); the uninstaller only removes the entries naming its folder.

#ifndef AppVersion
  #error AppVersion is needed (tools/make_installer.py)
#endif
#ifndef Source
  #error Source is needed (tools/make_installer.py)
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif
#ifndef OutputName
  #define OutputName "RadiQ-Player-" + AppVersion + "-windows-setup"
#endif

#define AppName "RadiQ Player"
#define WindowExe "RadiQ Player.exe"
#define EngineExe "radiq-engine.exe"

[Setup]
; never change the AppId: Windows knows the installed player by it (upgrades, Apps & features)
AppId={{700AE83C-D76A-4CA2-8433-DBF551433B22}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=RadiQ
AppPublisherURL=https://www.radiq.io/
AppSupportURL=https://www.radiq.io/
AppUpdatesURL=https://www.radiq.io/
AppComments=An automation player for radio stations
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} setup
VersionInfoProductName={#AppName}
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DefaultGroupName={#AppName}
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#WindowExe}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
#ifdef Icon
SetupIconFile={#Icon}
#endif
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; it closes a running player itself (PrepareToInstall), so Windows' own "files in use" page isn't needed
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#Source}\{#WindowExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Source}\{#EngineExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Source}\README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Source}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; the previous version's Python and Qt: an older file left among the new ones could be loaded by mistake
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\.previous"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#WindowExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#WindowExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#WindowExe}"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; what updates added (updater.py keeps the version before in .previous) and the downloaded updates; only the
; player's own names, never the whole folder (someone may have chosen a folder with other files in it)
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\.previous"
Type: files; Name: "{app}\.radiq-write-test"
Type: dirifempty; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\{#AppName}\updates"
Type: dirifempty; Name: "{localappdata}\{#AppName}"

[Messages]
FinishedLabel=Setup has installed [name] on this computer.%n%nThe station's settings, schedule, music library and play log are kept in %APPDATA%\RadiQ Player.
ConfirmUninstall=Are you sure you want to remove %1?%n%nThe station's settings, schedule, music library and play log (in %APPDATA%\RadiQ Player) are kept.

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  WindowEntry = 'RadiQ Player Window';   { radiq_player_window.LOGON_ENTRY }
  EngineEntry = 'RadiQ Player Engine';   { engine/src/service.rs entry() }

{ The running player's programs (the window, its watchdog, the engine and the engine's watchdog), from any folder:
  an unzipped copy too, which would otherwise keep the station's data folder and answer for the new one. A
  development engine (cargo's target folder) is left alone. Stop: ended first. True when some are (still) running. }
function PlayerRunning(Stop: Boolean): Boolean;
var
  Cmd: String;
  Code: Integer;
begin
  Cmd := '$p = Get-Process -Name ''RadiQ Player'',''radiq-engine'' -ErrorAction SilentlyContinue | ' +
         'Where-Object { -not ($_.Path -like ''*\target\*'') }; ';
  if Stop then
    Cmd := Cmd + 'if ($p) { $p | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; ' +
                 '$p = $p | Where-Object { -not $_.HasExited } }; ';
  Cmd := Cmd + 'if ($p) { exit 1 } else { exit 0 }';
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Cmd + '"',
              '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Code := 0;
  Result := Code = 1;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if PlayerRunning(False) then
  begin
    if SuppressibleMsgBox('RadiQ Player is open. Setup will close it (it stops playing until it opens again, ' +
                          'at the end of setup).' + #13#10#13#10 + 'Close it now?',
                          mbConfirmation, MB_YESNO, IDYES) <> IDYES then
      Result := 'RadiQ Player is still open. Close it (File > Shut down the engine) and run setup again.'
    else if PlayerRunning(True) then
      Result := 'RadiQ Player could not be closed. Close it (File > Shut down the engine) and run setup again.';
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  if PlayerRunning(False) then
  begin
    if SuppressibleMsgBox('RadiQ Player is open. It will be closed (it stops playing).' + #13#10#13#10 + 'Close it and remove it?',
                          mbConfirmation, MB_YESNO, IDYES) <> IDYES then
      Result := False
    else if PlayerRunning(True) then
    begin
      SuppressibleMsgBox('RadiQ Player could not be closed. Close it (File > Shut down the engine) and try again.',
                         mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

{ The Run entries that start this copy at logon go with it (one pointing at another copy stays). }
procedure ForgetEntry(Name: String);
var
  Value: String;
begin
  if RegQueryStringValue(HKCU, RunKey, Name, Value) and (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Value)) > 0) then
    RegDeleteValue(HKCU, RunKey, Name);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    ForgetEntry(WindowEntry);
    ForgetEntry(EngineEntry);
  end;
end;
