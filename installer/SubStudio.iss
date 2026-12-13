; 字幕工坊 · SubStudio
; GitHub Actions / 本地构建共用安装包脚本
; 用法：ISCC.exe /DMyAppVersion=1.27.3 installer\SubStudio.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

#define MyAppName "字幕工坊"
#define MyAppPublisher "SubStudio contributors"
#define MyAppExeName "SubStudio.exe"
#define MyAppId "{{8E31C7A6-4F6D-4A29-9E42-6E7E8B2D5A11}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\SubStudio
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
OutputBaseFilename=SubStudio-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=..\LICENSE

[Languages]
; 默认英语安装界面，避免不同 Inno Setup 发行版缺少中文语言文件导致编译失败
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; 主程序和完整运行时
Source: "..\dist\SubStudio\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

; 安装包自带 Whisper tiny，安装后可立即试用
Source: "..\data\models\fw-tiny\*"; DestDir: "{app}\data\models\fw-tiny"; Flags: recursesubdirs createallsubdirs ignoreversion skipifsourcedoesntexist

; 默认识别引擎：Whisper tiny
Source: "settings.json"; DestDir: "{app}\data"; DestName: "settings.json"; Flags: onlyifdoesntexist

; 文档与许可证
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\在线视频下载-Cookie说明.txt"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\首次使用-下载基础模型.txt"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\data\cache"
Type: filesandordirs; Name: "{app}\data\logs"
