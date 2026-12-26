#pragma codepage 65001

#define AppName "Merodita 云试听"
#define AppVersion "3.4.0"
#define AppPublisher "Merodita"
#define AppExeName "Merodita.exe"

[Setup]
AppId={{D7345056-EF85-4AE1-8D05-07C3E440EF86}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} 安装程序
VersionInfoCompany={#AppPublisher}
DefaultDirName={localappdata}\Programs\Merodita
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
AllowNoIcons=yes
OutputDir=..\release
OutputBaseFilename=MeroditaSetup-{#AppVersion}
SetupIconFile=..\merodita\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
LanguageDetectionMethod=none
ShowLanguageDialog=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："

[Files]
Source: "..\release_build\onedir\dist\Merodita\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\USER_GUIDE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\merodita\assets\icon.ico"; DestDir: "{app}"; DestName: "Merodita.ico"; Flags: ignoreversion
Source: "..\LICENSES\*"; DestDir: "{app}\LICENSES"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 3.3.0 removed these eight cable flavours.  Delete stale files from an
; in-place upgrade so the installed catalog and source catalog match.
Type: files; Name: "{app}\_internal\merodita\assets\devices\headphone\bright.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\headphone\silk.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\headphone\vintage.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\headphone\warm.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\interconnect\bright.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\interconnect\silk.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\interconnect\vintage.svg"
Type: files; Name: "{app}\_internal\merodita\assets\devices\interconnect\warm.svg"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\Merodita.ico"; WorkingDir: "{app}"
Name: "{group}\使用说明"; Filename: "{app}\USER_GUIDE.txt"
Name: "{group}\第三方许可"; Filename: "{app}\THIRD_PARTY_NOTICES.txt"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\Merodita.ico"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent
