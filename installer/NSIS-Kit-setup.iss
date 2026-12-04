; ============================================================================================
;  NSIS-Kit 安装器（Inno Setup）
;  内容：NSIS-Kit.py（定位/解包/编码还原）+ bin\7z.exe（7-Zip 完整版）+ NSIS-Kit.cmd
;  默认安装到 D:\Tools\NSIS-Kit；可选加入系统 PATH；卸载时按备份精确还原 PATH
;  产物： Output\NSIS-Kit-Setup-<版本>.exe
; ============================================================================================

#define MyAppName "NSIS-Kit"
#define MyAppVersion "1.0.0"
; 与 deps.json 保持一致；升级 7-Zip 时同步改这里
#define SevenZipVersion "26.05"
#define DefaultInstallDir "D:\Tools\NSIS-Kit"
#define MyAppPublisher "local toolchain"
#define ProjectUrl "https://github.com/Zerin-emm/Innosetup-Script"

[Setup]
AppId={{B4D2E7A1-9C63-4F58-8E2B-1A7D5F90C3E4}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion} · 7-Zip {#SevenZipVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#ProjectUrl}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} {#MyAppVersion} 安装器
VersionInfoCopyright=© local toolchain
DefaultDirName={#DefaultInstallDir}
DisableDirPage=auto
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=Output
OutputBaseFilename=NSIS-Kit-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern dynamic
ChangesEnvironment=yes
AllowUNCPath=no
UninstallDisplayName={#MyAppName} {#MyAppVersion}
UninstallDisplayIcon={app}\bin\7zz.exe
InfoAfterFile=assets\after.txt

[Languages]
Name: "chinese"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "addtopath"; Description: "将 NSIS-Kit 加入系统 PATH（任意目录可直接调用）"; GroupDescription: "安装选项："
Name: "desktopicon"; Description: "创建命令提示符快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Icons]
Name: "{autoprograms}\{#MyAppName}\NSIS-Kit 命令提示符"; Filename: "{sys}\cmd.exe"; Parameters: "/K chcp 65001>nul & echo NSIS-Kit & cd /d ""{app}"""; WorkingDir: "{app}"; Comment: "在 NSIS-Kit 目录打开命令提示符"
Name: "{autodesktop}\{#MyAppName} 命令提示符"; Filename: "{sys}\cmd.exe"; Parameters: "/K chcp 65001>nul & cd /d ""{app}"""; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{sys}\cmd.exe"; Parameters: "/c """"{app}\NSIS-Kit.cmd"" selftest > ""{app}\selftest.log"" 2>&1"""; WorkingDir: "{app}"; Description: "运行自检（写入 selftest.log）"; Flags: postinstall runhidden skipifsilent

[InstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: files; Name: "{app}\bin\7z.exe"
Type: files; Name: "{app}\bin\7z.dll"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
Type: files; Name: "{app}\selftest.log"

[Files]
Source: "..\NSIS-Kit.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NSIS-Kit.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\deps.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\bin\7zz.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "..\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "assets\after.txt"; Flags: dontcopy

[Code]
const
  EnvKey = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  EnvPathValue = 'Path';
  BackupKey = 'Software\NSIS-Kit\InstallerState';

var
  PathOk: Boolean;

{ ---------- 工具函数 ---------- }

function NormalizeDir(const Dir: String): String;
begin
  Result := Lowercase(Trim(Dir));
  while (Length(Result) > 0) and (Result[Length(Result)] = '\') do
    Delete(Result, Length(Result), 1);
end;

function TrimTrailingSemicolons(const S: String): String;
begin
  Result := S;
  while (Length(Result) > 0) and (Result[Length(Result)] = ';') do
    Delete(Result, Length(Result), 1);
end;

function BuildExpectedPath(const Backup, Dir: String): String;
var
  B: String;
begin
  B := TrimTrailingSemicolons(Backup);
  if B = '' then
    Result := Dir
  else
    Result := B + ';' + Dir;
end;

function PathHasDir(const PathValue, Dir: String): Boolean;
var
  Rest, Item, Target: String;
  P: Integer;
begin
  Result := False;
  Target := NormalizeDir(Dir);
  Rest := PathValue;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Item := Rest;
      Rest := '';
    end
    else
    begin
      Item := Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, Length(Rest) - P);
    end;
    if NormalizeDir(Item) = Target then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function RemoveDirFromPath(const PathValue, Dir: String): String;
var
  LP, LD: String;
  P, After: Integer;
begin
  Result := PathValue;
  if PathValue = '' then
    Exit;

  LP := Lowercase(PathValue);
  LD := NormalizeDir(Dir);

  if LP = LD then
  begin
    Result := '';
    Exit;
  end;

  if (Copy(LP, 1, Length(LD)) = LD)
     and (Length(LP) > Length(LD))
     and (LP[Length(LD) + 1] = ';') then
  begin
    Result := Copy(PathValue, Length(LD) + 2, Length(PathValue) - Length(LD) - 1);
    Exit;
  end;

  P := Pos(';' + LD, LP);
  if P = 0 then
    Exit;

  After := P + 1 + Length(LD);
  if (After <= Length(LP)) and (LP[After] <> ';') then
    Exit;

  Result := Copy(PathValue, 1, P - 1) + Copy(PathValue, After, Length(PathValue) - After + 1);
end;

procedure BroadcastEnvChange();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\cmd.exe'),
    '/c ""set __dummy=1""', '', SW_HIDE, ewWaitUntilTerminated, Code);
  { 广播 WM_SETTINGCHANGE；用 PowerShell 里的一行 Add-Type 太重，
    这里改用 Inno 自带的 SendMessageTimeout 通过外部 rundll32 不可行，
    故退化为：写注册表后由 ChangesEnvironment 提示用户重开终端 }
end;

{ ---------- PATH 管理 ---------- }

procedure AddToSystemPath();
var
  OldPath, Dir: String;
begin
  Dir := ExpandConstant('{app}');
  if not RegQueryStringValue(HKLM, EnvKey, EnvPathValue, OldPath) then
    OldPath := '';
  if PathHasDir(OldPath, Dir) then
    Exit;

  RegWriteStringValue(HKLM, BackupKey, 'PathBackup', OldPath);
  RegWriteStringValue(HKLM, BackupKey, 'AddedDir', Dir);
  RegWriteExpandStringValue(HKLM, EnvKey, EnvPathValue, BuildExpectedPath(OldPath, Dir));
end;

procedure RemoveFromSystemPath();
var
  OldPath, NewPath, Dir, Backup, AddedDir: String;
  Restored: Boolean;
begin
  Dir := ExpandConstant('{app}');
  if not RegQueryStringValue(HKLM, EnvKey, EnvPathValue, OldPath) then
    Exit;
  if not PathHasDir(OldPath, Dir) then
    Exit;

  Restored := False;
  NewPath := '';

  if RegQueryStringValue(HKLM, BackupKey, 'PathBackup', Backup)
     and RegQueryStringValue(HKLM, BackupKey, 'AddedDir', AddedDir) then
    if (NormalizeDir(AddedDir) = NormalizeDir(Dir))
       and (Lowercase(OldPath) = Lowercase(BuildExpectedPath(Backup, Dir))) then
    begin
      NewPath := Backup;
      Restored := True;
    end;

  if not Restored then
    NewPath := RemoveDirFromPath(OldPath, Dir);

  RegWriteExpandStringValue(HKLM, EnvKey, EnvPathValue, NewPath);
  RegDeleteValue(HKLM, BackupKey, 'PathBackup');
  RegDeleteValue(HKLM, BackupKey, 'AddedDir');
  RegDeleteKeyIfEmpty(HKLM, BackupKey);
end;

{ ---------- 环境检查 ---------- }

function FindPython(): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists('D:\Tools\Python\python.exe') then
    Result := 'D:\Tools\Python\python.exe'
  else if Exec(ExpandConstant('{sys}\cmd.exe'), '/c where python >nul 2>nul', '',
               SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0) then
    Result := 'python';
end;

function InitializeSetup(): Boolean;
var
  Py: String;
begin
  Result := True;
  Py := FindPython();
  if Py = '' then
    if MsgBox('未检测到 Python。NSIS-Kit 需要 Python 3.9+ 才能运行（7zz.exe 已随包附带）。' + #13#10#13#10 +
              '可以现在继续安装，装好 Python 后把 python.exe 加入 PATH 即可使用。' + #13#10#13#10 +
              '是否继续？', mbConfirmation, MB_YESNO) = IDNO then
      Result := False;
end;

{ ---------- 页面提示 ---------- }

procedure CurPageChanged(CurPageID: Integer);
var
  P, Note, EngineNote: String;
  Ver: String;
begin
  if CurPageID <> wpFinished then
    Exit;

  { 读实际安装后的引擎版本，确保与界面声明一致 }
  EngineNote := '解包引擎：7-Zip {#SevenZipVersion}（官方源码构建 7zz.exe，含 NSIS_SCRIPT）';
  if GetVersionNumbersString(ExpandConstant('{app}\bin\7zz.exe'), Ver) then
    EngineNote := '解包引擎：7-Zip ' + Ver + '（官方源码构建 7zz.exe，含 NSIS_SCRIPT）';

  if not RegQueryStringValue(HKLM, EnvKey, EnvPathValue, P) then
    P := '';
  PathOk := PathHasDir(P, ExpandConstant('{app}'));

  if WizardIsTaskSelected('addtopath') and PathOk then
    Note := '已确认：' + ExpandConstant('{app}') + ' 已加入系统 PATH。新开的终端里可直接执行 NSIS-Kit。'
  else if PathOk then
    Note := '检测到 ' + ExpandConstant('{app}') + ' 已在系统 PATH 中。'
  else
    Note := '注意：' + ExpandConstant('{app}') + ' 未在系统 PATH 中。' + #13#10 +
            '如需全局调用，请重新运行安装并勾选「加入系统 PATH」，或手动把该目录加进 PATH。';

  WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10 + #13#10 +
    EngineNote + #13#10 + Note;
end;

{ ---------- 安装 / 卸载钩子 ---------- }

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    if WizardIsTaskSelected('addtopath') then
      AddToSystemPath();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveFromSystemPath();
end;
