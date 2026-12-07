#ifndef AppVersion
  #define AppVersion "1.70.0"
#endif
[Setup]
AppId={{3846C087-2D0A-4D6B-8565-C0440479351D}
AppName=PA Agent Local
AppVersion={#AppVersion}
AppPublisher=PA Agent contributors
AppPublisherURL=https://github.com/williamjjj/PA_Agent
DefaultDirName={localappdata}\Programs\PA Agent
DefaultGroupName=PA Agent
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=PA-Agent-{#AppVersion}-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\pa_agent\gui\assets\pa-agent.ico
DisableProgramGroupPage=yes
DisableDirPage=yes
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\PA-Agent.exe

[InstallDelete]
; Replace only this application's version metadata during an in-place update.
Type: filesandordirs; Name: "{app}\_internal\pa_agent-*.dist-info"
Type: filesandordirs; Name: "{app}\_internal\pa_agent.egg-info"
; Retired program assets only; user data/quant remains intact.
Type: filesandordirs; Name: "{app}\_internal\third_party\AlphaGPT"

[Files]
; Match the root user-data folder only; provider packages also contain data/.
Source: "..\dist\PA-Agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "\portable.flag,\data\*"

[Icons]
Name: "{group}\PA Agent"; Filename: "{app}\PA-Agent.exe"; WorkingDir: "{app}"; IconFilename: "{app}\_internal\pa_agent\gui\assets\pa-agent.ico"; AppUserModelID: "PAAgent.Desktop"
Name: "{autodesktop}\PA Agent"; Filename: "{app}\PA-Agent.exe"; WorkingDir: "{app}"; IconFilename: "{app}\_internal\pa_agent\gui\assets\pa-agent.ico"; AppUserModelID: "PAAgent.Desktop"
Name: "{group}\卸载 PA Agent"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\pa-agent-cli.exe"; Parameters: "integrate --target all"; Flags: runhidden waituntilterminated
Filename: "{app}\PA-Agent.exe"; Description: "启动 PA Agent"; Flags: nowait postinstall skipifsilent
