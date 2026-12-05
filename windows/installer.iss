; Inno Setup 6 script. Compile with build.ps1 (or: ISCC /DAppVersion=3.17.0 installer.iss). Produces dist\PacMan-Setup.exe.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1D2C54-8B7E-4A55-9C31-7C2F1B7A9E10}
AppName=PacMan
AppVersion={#AppVersion}
AppPublisher=PacMan
DefaultDirName={autopf}\PacMan
DefaultGroupName=PacMan
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=PacMan-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\PacMan.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; no administrator rights needed: installs for the current user, so updates and the microphone/Ollama just work
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; updates: close the running PacMan, replace the program files, start it again. User data lives in %APPDATA%\PacMan and is never touched.
CloseApplications=yes
RestartApplications=yes
UsePreviousAppDir=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startupicon"; Description: "Start PacMan when I sign in to Windows (always-on listening)"; GroupDescription: "Startup:"; Flags: unchecked

[Files]
Source: "..\dist\PacMan\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\PacMan"; Filename: "{app}\PacMan.exe"
Name: "{autodesktop}\PacMan"; Filename: "{app}\PacMan.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "PacMan"; ValueData: """{app}\PacMan.exe"" --background"; Tasks: startupicon; Flags: uninsdeletevalue

[Run]
Filename: "{app}\PacMan.exe"; Description: "Open PacMan now"; Flags: nowait postinstall skipifsilent

[Code]
function OllamaInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{localappdata}\Programs\Ollama\ollama.exe')) or FileExists(ExpandConstant('{autopf}\Ollama\ollama.exe'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not OllamaInstalled) and (not WizardSilent) then
    MsgBox('PacMan uses Ollama for its local AI, and it was not found on this PC.' + #13#10 + #13#10 +
           'Install it from ollama.com/download (one click), then open PacMan - it will detect Ollama and your graphics card, and offer the right model.',
           mbInformation, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Dir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Dir := ExpandConstant('{userappdata}\PacMan');
    if DirExists(Dir) and (not UninstallSilent) then
      if MsgBox('Also delete your PacMan data (memory, conversations, settings, projects)?' + #13#10 + Dir + #13#10 + #13#10 +
                'Choose No to keep it for a future install.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Dir, True, True, True);
  end;
end;
