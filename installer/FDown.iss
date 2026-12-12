; Bộ cài FDown (Inno Setup 6). Build: iscc /DAppVer=1.1.0 installer\FDown.iss
#ifndef AppVer
  #define AppVer "1.0.0"
#endif

[Setup]
AppId={{6B1E4C2A-9D7F-4F3B-A8E2-5C0D7F9A1B34}
AppName=FDown
AppVersion={#AppVer}
AppVerName=FDown {#AppVer}
AppPublisher=FDown
AppPublisherURL=https://github.com/luongthevietpt-rgb/FDown
AppUpdatesURL=https://github.com/luongthevietpt-rgb/FDown/releases
DefaultDirName={localappdata}\Programs\FDown
DefaultGroupName=FDown
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=FDown-Setup-{#AppVer}
SetupIconFile=..\logo.ico
UninstallDisplayIcon={app}\FDown.exe
UninstallDisplayName=FDown
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng FDown ngoài Desktop"; GroupDescription: "Biểu tượng:"

[InstallDelete]
; xoá file cũ của bản trước để tránh lẫn thư viện khi cập nhật
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\FDown\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\FDown"; Filename: "{app}\FDown.exe"
Name: "{autodesktop}\FDown"; Filename: "{app}\FDown.exe"; Tasks: desktopicon

[Run]
; chạy cả khi cài im lặng (tự cập nhật) để app tự mở lại
Filename: "{app}\FDown.exe"; Description: "Mở FDown"; Flags: nowait postinstall

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
