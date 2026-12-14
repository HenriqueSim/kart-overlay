; Inno Setup: one file to download, installs without administrator rights.
; ISCC /DVersion=1.0 packaging\windows.iss
#ifndef Version
  #define Version "0.0"
#endif

[Setup]
AppId={{6E0B5B0B-6A2E-4B3B-9C1E-3F6E4B7D2A51}
AppName=Kart Overlay
AppVersion={#Version}
AppPublisher=Kart Overlay
DefaultDirName={autopf}\Kart Overlay
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
WizardStyle=modern
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Kart Overlay.exe
Compression=lzma2
SolidCompression=yes
OutputDir=..\release
OutputBaseFilename=Kart-Overlay-Windows

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; files of the previous version
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Kart Overlay\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Kart Overlay"; Filename: "{app}\Kart Overlay.exe"
Name: "{autodesktop}\Kart Overlay"; Filename: "{app}\Kart Overlay.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Kart Overlay.exe"; Description: "{cm:LaunchProgram,Kart Overlay}"; Flags: nowait postinstall skipifsilent
