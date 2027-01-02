; Build using tools/windows/build.py. The build supplies paths to the verified payload and language file.
[Setup]
AppId={{642D9171-9D66-4EE6-946F-9C753F74D378}
AppName=方舟助手
AppVersion={#Version}
AppVerName=方舟助手 {#Version}
AppPublisher=HuangJiar
AppPublisherURL=https://github.com/HuangJiar/ArkAxis/tree/desktop-assistant
AppSupportURL=https://github.com/HuangJiar/ArkAxis/issues
AppUpdatesURL=https://github.com/HuangJiar/ArkAxis/releases
VersionInfoVersion={#Version}.0
VersionInfoDescription=方舟助手安装程序
VersionInfoProductName=ArkDot 方舟助手
VersionInfoCompany=HuangJiar
DefaultDirName={localappdata}\Programs\ArkDot
DefaultGroupName=方舟助手
DisableDirPage=no
DisableProgramGroupPage=yes
DisableReadyPage=no
DirExistsWarning=auto
UsePreviousAppDir=yes
UsePreviousTasks=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
WizardStyle=modern dynamic
WizardImageFile={#Art}\WizardSide.png
WizardSmallImageFile={#Art}\WizardSmall.png
SetupIconFile={#Art}\ArkDot.ico
UninstallDisplayIcon={app}\ArkDot.exe
UninstallDisplayName=方舟助手 {#Version}
UninstallFilesDir={app}\uninstall
AppMutex=Local\ArkDot.Desktop.Bundle.642D9171
CloseApplications=no
RestartApplications=no
Compression=lzma2/normal
SolidCompression=yes
OutputDir={#Output}
OutputBaseFilename=ArkDot-{#Version}-windows-x64-setup
SetupLogging=no

[Languages]
Name: "zhcn"; MessagesFile: "{#Chinese}"

[Messages]
SelectDirDesc=选择方舟助手的安装位置
SelectDirLabel3=程序将安装在下列文件夹中。个人方案与设置单独保存在当前用户的数据目录，卸载时会保留。
SelectTasksDesc=选择快捷方式
SelectTasksLabel2=开始菜单中会添加方舟助手。你也可以在桌面上创建快捷方式。
FinishedHeadingLabel=方舟助手已安装
FinishedLabelNoIcons=首次启动时请确认 Windows 管理员权限。本次会话的录制和接管将共用这次授权。
FinishedLabel=启动时请确认 Windows 管理员权限。本次会话的录制和接管将共用这次授权。

[Tasks]
Name: "desktopicon"; Description: "在桌面上创建方舟助手快捷方式(&D)"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\方舟助手"; Filename: "{app}\ArkDot.exe"; WorkingDir: "{app}"; AppUserModelID: "ArkDot.Desktop"; Comment: "公招识别、操作轴与局中接管"
Name: "{userdesktop}\方舟助手"; Filename: "{app}\ArkDot.exe"; WorkingDir: "{app}"; AppUserModelID: "ArkDot.Desktop"; Tasks: desktopicon; Comment: "公招识别、操作轴与局中接管"

[InstallDelete]
Type: files; Name: "{userdesktop}\方舟助手.lnk"; Check: RemovePreviousDesktopLink

[Run]
Filename: "{app}\ArkDot.exe"; WorkingDir: "{app}"; Description: "启动方舟助手（本次会话需要管理员权限）"; Flags: nowait postinstall skipifsilent shellexec

[Code]
function RemovePreviousDesktopLink: Boolean;
var
  Shell, Link: Variant;
  FileName: String;
begin
  Result := False;
  FileName := ExpandConstant('{userdesktop}\方舟助手.lnk');
  if WizardIsTaskSelected('desktopicon') or not FileExists(FileName) or
     not FileExists(ExpandConstant('{app}\uninstall\unins000.exe')) then
    Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(FileName);
    Result := CompareText(Link.TargetPath, ExpandConstant('{app}\ArkDot.exe')) = 0;
  except
    Log('保留无法核实来源的桌面快捷方式。');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Selected, DataRoot: String;
  MajorMinor, PatchBuild: Cardinal;
begin
  Result := '';
  Selected := AddBackslash(ExpandFileName(ExpandConstant('{app}')));
  DataRoot := AddBackslash(ExpandFileName(ExpandConstant('{localappdata}\ArkDot')));
  if (Pos(Uppercase(DataRoot), Uppercase(Selected)) = 1) or
     (Length(Selected) <= 3) or DirExists(Selected + '.git') then
    Result := '请选择单独的程序目录，避免覆盖个人数据、源码或磁盘根目录。'
  else if FileExists(Selected + 'ArkDot.exe') then
  begin
    if not FileExists(Selected + 'app\distribution.json') or
       not FileExists(Selected + 'uninstall\unins000.exe') then
      Result := '所选目录中有其他程序或便携版。请改用单独的安装目录。'
    else if GetVersionNumbers(Selected + 'ArkDot.exe', MajorMinor, PatchBuild) and
      ((MajorMinor > {#VersionMS}) or ((MajorMinor = {#VersionMS}) and (PatchBuild > {#VersionLS}))) then
      Result := '所选目录已有更新版本。请使用新版本安装包。';
  end;
end;
