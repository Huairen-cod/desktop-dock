; 桌面分类栏 安装包脚本（Inno Setup 6）
; 编译后生成 Output\桌面分类栏_安装包.exe

#define MyAppName "桌面分类栏"
#define MyAppVersion "1.1.4"
#define MyAppPublisher "DesktopDock"
#define MyAppExeName "桌面分类栏.exe"
#define MySrcDir "程序"

[Setup]
AppId={{A7E4C2D1-6B93-4F58-9E1A-3D2C8F4B7A10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
; 用 onedir 版：中文路径下也能正常运行（onefile 在中文路径解压会失败）
DefaultDirName={userpf}\{#MyAppName}
DefaultGroupName={#MyAppName}
; 强制每次安装（含覆盖安装/升级）都显示「选择安装位置」页，默认 auto 会在升级时隐藏
DisableDirPage=no
DisableProgramGroupPage=yes
OutputDir={#SourcePath}\Output
OutputBaseFilename=桌面分类栏_安装包
SetupIconFile={#SourcePath}\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
; 用户级安装，不需要管理员权限
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline

[Languages]
Name: "chinese"; MessagesFile: "{#SourcePath}\ChineseSimpl.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "其他:"; Flags: unchecked
Name: "startupicon"; Description: "开机自动运行"; GroupDescription: "其他:"; Flags: unchecked

[Files]
; onedir 整个文件夹打进安装包，保持原有目录结构
Source: "{#SourcePath}\{#MySrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourcePath}\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; 开始菜单快捷方式 —— 程序因此出现在开始菜单「所有应用」列表里
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon
; 桌面一键卸载入口（始终创建，方便直接删除）
Name: "{autodesktop}\一键卸载{#MyAppName}"; Filename: "{uninstallexe}"; IconFilename: "{uninstallexe}"

[Registry]
; 开机自启（用户级），与程序内菜单开关一致
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DesktopDock"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: startupicon

[Run]
; 安装结束时可选立即启动
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: postinstall nowait skipifsilent
