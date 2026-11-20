; Installer for Arsip. Installs per-user so no administrator rights are needed,
; which also keeps the app writable for its own updates.
#define AppName "Arsip"
#define AppVersion "1.0.0"
#define AppPublisher "Ahmad Lazim"
#define AppExe "Arsip.exe"

[Setup]
AppId={{9E6B1C24-5D3A-4F7B-9C11-2A8E4D6F0B33}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release
OutputBaseFilename=Arsip-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=..\assets\arsip.ico
AppSupportURL=https://github.com/Ahmadlazim-03/unair-repository-downloader
AppUpdatesURL=https://github.com/Ahmadlazim-03/unair-repository-downloader/releases

[Languages]
Name: "id"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Buat pintasan di Desktop"; GroupDescription: "Pintasan tambahan:"

[Files]
Source: "..\release\Arsip\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Jalankan {#AppName} sekarang"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The cached eduVPN token belongs to this app and should not outlive it.
Type: filesandordirs; Name: "{localappdata}\Arsip"
