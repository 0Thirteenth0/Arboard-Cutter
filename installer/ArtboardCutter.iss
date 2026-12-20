#define MyAppName "Artboard Cutter"
#include "version.iss"
#define MyAppPublisher "Artboard Cutter"
#define MyAppExeName "ArtboardCutter.exe"
#define AppIconSource "..\assets\artboard_cutter.ico"
; Explorer can retain the old icon when the executable path survives an upgrade.
#define AppIconName "ArtboardCutter-" + Copy(GetSHA256OfFile(AddBackslash(SourcePath) + AppIconSource), 1, 12) + ".ico"
#ifndef AppExePath
  #define AppExePath "..\dist\" + MyAppExeName
#endif

[Setup]
AppId={{A75D242E-FE4F-4F65-A90D-12F43A7EA644}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}.0
VersionInfoProductTextVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\Artboard Cutter
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\release
OutputBaseFilename=ArtboardCutter-{#MyAppVersion}-Setup
SetupIconFile={#AppIconSource}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
UninstallDisplayIcon={app}\{#AppIconName}
ChangesAssociations=yes
LicenseFile=..\LICENSE
AppPublisherURL=https://github.com/0Thirteenth0/Artboard-Cutter
AppSupportURL=https://github.com/0Thirteenth0/Artboard-Cutter/issues
AppUpdatesURL=https://github.com/0Thirteenth0/Artboard-Cutter/releases/latest

[InstallDelete]
; Retire only the named runtime notices from 1.3.0 and 1.4.0.
Type: files; Name: "{app}\licenses\TkDND\tkdnd.tcl"
Type: dirifempty; Name: "{app}\licenses\TkDND"
Type: files; Name: "{app}\licenses\TclTk\license.terms"
Type: dirifempty; Name: "{app}\licenses\TclTk"
Type: files; Name: "{app}\licenses\tkinterdnd2\tkinterdnd2-0.6.2.dist-info\licenses\LICENSE"
Type: dirifempty; Name: "{app}\licenses\tkinterdnd2\tkinterdnd2-0.6.2.dist-info\licenses"
Type: dirifempty; Name: "{app}\licenses\tkinterdnd2\tkinterdnd2-0.6.2.dist-info"
Type: dirifempty; Name: "{app}\licenses\tkinterdnd2"
; The 1.2.4 installer used a version-specific path. Keep any unrelated files.
Type: files; Name: "{app}\licenses\Pillow\pillow-12.3.0.dist-info\licenses\LICENSE"
Type: dirifempty; Name: "{app}\licenses\Pillow\pillow-12.3.0.dist-info\licenses"
Type: dirifempty; Name: "{app}\licenses\Pillow\pillow-12.3.0.dist-info"

[Files]
Source: "{#AppExePath}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AppIconSource}"; DestDir: "{app}"; DestName: "{#AppIconName}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\build\qt\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#AppIconName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#AppIconName}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Registry]
Root: HKA; Subkey: "Software\Classes\.artboard-job"; ValueType: string; ValueName: ""; ValueData: "ArtboardCutter.Job"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKA; Subkey: "Software\Classes\ArtboardCutter.Job"; ValueType: string; ValueName: ""; ValueData: "Artboard Cutter Job"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\ArtboardCutter.Job\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppIconName},0"
Root: HKA; Subkey: "Software\Classes\ArtboardCutter.Job\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
