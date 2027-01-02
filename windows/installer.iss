; Inno Setup 6 script. Compile with build.ps1 (or: ISCC /DAppVersion=3.17.0 installer.iss). Produces dist\Pakman-Setup.exe.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1D2C54-8B7E-4A55-9C31-7C2F1B7A9E10}
AppName=Pakman
AppVersion={#AppVersion}
AppPublisher=Pakman
DefaultDirName={autopf}\Pakman
DefaultGroupName=Pakman
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=Pakman-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Pakman.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; no administrator rights needed: installs for the current user, so updates and the microphone/Ollama just work
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; updates: close the running PacMan, replace the program files, start it again. User data lives in %APPDATA%\PacMan and is never touched.
CloseApplications=force
RestartApplications=yes
UsePreviousAppDir=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startupicon"; Description: "Start Pakman when I sign in to Windows (runs in the background: tray, hotkey, status orb)"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\Pakman\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Pakman"; Filename: "{app}\Pakman.exe"
Name: "{autodesktop}\Pakman"; Filename: "{app}\Pakman.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PacMan"; ValueData: """{app}\Pakman.exe"" --background"; Tasks: startupicon; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Pakman.exe"; Description: "Open Pakman now"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopPakman;
var rc: Integer;
begin
  { the app, its tray icon and its audio helper processes are all Pakman.exe: stop them all so files can be replaced (no "unable to close applications" box) }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM Pakman.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Sleep(1200);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopPakman;
  Result := '';
end;

function InitializeUninstall: Boolean;
begin
  StopPakman;
  Result := True;
end;

function OllamaInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe')) or FileExists(ExpandConstant('{autopf}\Ollama\ollama.exe'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not OllamaInstalled) and (not WizardSilent) then
    MsgBox('Pakman uses Ollama for its local AI, and it was not found on this PC.' + #13#10 + #13#10 +
           'Install it from ollama.com/download (one click), then open Pakman - it will detect Ollama and your graphics card, and offer the right model.',
           mbInformation, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Dir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Dir := ExpandConstant('{userappdata}\PacMan');
    if DirExists(Dir) and (not UninstallSilent) then
      if MsgBox('Also delete your Pakman data (memory, conversations, settings, projects)?' + #13#10 + Dir + #13#10 + #13#10 +
                'Choose No to keep it for a future install.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Dir, True, True, True);
  end;
end;
