#define MyAppName "校园网一键认证"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "CampusNetLogin"
#define MyAppExeName "CampusNetLogin.exe"

[Setup]
AppId={{8F3B2E6A-6F1C-4D8B-9C2A-7E5D4B1A9C30}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\CampusNetLogin
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; Some managed Windows profiles deny HKCU uninstall-key writes. The Start Menu
; uninstall shortcut remains available, so skip the optional registry entry.
CreateUninstallRegKey=no
OutputDir=..\dist\installer
OutputBaseFilename=校园网一键认证-安装程序-v{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
AppMutex=Local\CampusNetLogin_SingleInstance
VersionInfoVersion=0.1.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "chinesesimp"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："; Flags: checkedonce
Name: "autostart"; Description: "开机自动启动（推荐）"; GroupDescription: "启动选项："; Flags: unchecked

[Files]
Source: "..\dist\CampusNetLogin\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; Place shortcuts directly in Programs instead of a subfolder. Some managed
; profiles deny creating new Start Menu directories but allow .lnk files.
Name: "{userprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{userprograms}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userstartup}\校园网自动认证"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--background"; WorkingDir: "{app}"; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{userstartup}\校园网自动认证.lnk"
Type: dirifempty; Name: "{app}"
