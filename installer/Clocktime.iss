#define ProductName "Clocktime"
#define Publisher "charcoaleat"
#define ExeName "Clocktime.exe"
#define ProjectURL "https://github.com/charcoaleat/Clocktime"

[Setup]
AppId=charcoaleat.Clocktime
AppName={#ProductName}
AppVersion={#ReleaseVersion}
AppPublisher={#Publisher}
AppPublisherURL={#ProjectURL}
AppSupportURL={#ProjectURL}/issues
AppUpdatesURL={#ProjectURL}/releases
VersionInfoVersion={#ReleaseVersion}.0
VersionInfoProductName={#ProductName}
VersionInfoCompany={#Publisher}
DefaultDirName={localappdata}\Programs\Clocktime
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex=Local\charcoaleat.Clocktime.SingleInstance
CloseApplications=no
RestartApplications=no
OutputBaseFilename=Clocktime-Setup-{#ReleaseVersion}-x64
SetupIconFile={#ReleaseIcon}
UninstallDisplayIcon={app}\{#ExeName}
WizardStyle=modern dynamic
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Clocktime"; Filename: "{app}\{#ExeName}"; AppUserModelID: "charcoaleat.Clocktime.Desktop"
Name: "{userdesktop}\Clocktime"; Filename: "{app}\{#ExeName}"; AppUserModelID: "charcoaleat.Clocktime.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\{#ExeName}"; Description: "{cm:LaunchProgram,Clocktime}"; Flags: nowait postinstall skipifsilent

[Code]
const
  StartupKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  StartupValue = 'Clocktime';

function InstalledStartupCommand: String;
begin
  Result := '"' + ExpandConstant('{app}\{#ExeName}') + '"';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  CurrentCommand: String;
begin
  if (CurStep = ssPostInstall) and
     RegQueryStringValue(HKCU, StartupKey, StartupValue, CurrentCommand) and
     (CompareText(CurrentCommand, InstalledStartupCommand) <> 0) then
    if not RegWriteStringValue(HKCU, StartupKey, StartupValue, InstalledStartupCommand) then
      Log('Could not update the existing Clocktime startup command.');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  CurrentCommand: String;
begin
  if (CurUninstallStep = usPostUninstall) and
     RegQueryStringValue(HKCU, StartupKey, StartupValue, CurrentCommand) and
     (CompareText(CurrentCommand, InstalledStartupCommand) = 0) then
    if not RegDeleteValue(HKCU, StartupKey, StartupValue) then
      Log('Could not remove the Clocktime startup command.');
end;
