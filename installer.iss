; Qingxin Translator - Inno Setup 安装脚本
; 此脚本生成无界面的安装引擎 payload；用户看到的是 installer_ui 自定义安装/卸载界面。
; 推荐通过 build_installer.py 构建；直接编译时仅生成 payload。

#ifndef MyAppGuid
#define MyAppGuid "A1B2C3D4-E5F6-7890-ABCD-EF1234567890"
#endif
#ifndef MyAppName
#define MyAppName "青欣翻译"
#endif
#ifndef MyAppGroup
#define MyAppGroup "青欣翻译"
#endif
#define MyAppNameEn "Qingxin Translator"
#include "version.iss"
#define MyAppPublisher "Qingxin"
#define MyAppExeName "QingxinTranslator.exe"

[Setup]
AppId={{{#MyAppGuid}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppCopyright=Copyright (C) 2024 {#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppNameEn}
DefaultGroupName={#MyAppGroup}
AllowNoIcons=yes
OutputDir=installer_output\_payload
OutputBaseFilename=QingxinTranslator-Payload-{#MyAppVersion}
; 安装程序图标
SetupIconFile=resources\icons\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; 语言
LanguageDetectionMethod=uilanguage
ShowLanguageDialog=no
; 外观
WizardSizePercent=100
WizardImageFile=resources\icons\app_128.png
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startupicon"; Description: "Launch at Windows startup"; GroupDescription: "Additional options:"; Flags: unchecked

[InstallDelete]
; 升级时清理旧版 _internal，避免旧 DLL/重复 OpenBLAS 残留（不触碰用户数据目录）
Type: filesandordirs; Name: "{app}\_internal"
; 清理旧版默认英文卸载快捷方式
Type: files; Name: "{group}\Uninstall {#MyAppName}.lnk"

[Files]
; 主程序（onedir 模式：整个目录递归安装，含 exe 与 _internal）
Source: "dist\QingxinTranslator\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 默认配置文件（安装到 {app}\data\config.json；使用资源模板，避免打包本地开发数据）
Source: "resources\default_config.json"; DestDir: "{app}\data"; DestName: "config.json"; Flags: ignoreversion
; 自定义卸载界面（先复制到临时目录运行，再调用 unins000.exe 完成实际卸载）
Source: "installer_ui\bin\QingxinUninstall.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; 开始菜单
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载{#MyAppName}"; Filename: "{app}\QingxinUninstall.exe"
; 桌面快捷方式
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; 开机自启动（可选）
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; \
    ValueType: string; ValueName: "Qingxin_Translator"; \
    ValueData: """{app}\{#MyAppExeName}"""; \
    Flags: uninsdeletevalue; Tasks: startupicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
; 应用内更新（静默安装且带 /RELAUNCH=1）：安装完成后自动重启应用
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: WantRelaunch

[UninstallDelete]
; 卸载时清理用户数据目录（可选，取消注释则卸载时删除数据）
; Type: filesandordirs; Name: "{app}\data"

[Code]
function WantRelaunch(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// 安装前检查是否正在运行
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  Result := True;
  // 尝试结束正在运行的进程
#ifndef TestBuild
  Exec('taskkill', '/F /IM {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
#endif
end;
