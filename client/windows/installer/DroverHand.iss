; Installs DroverHand for one Windows account, without administrator rights.
; client/windows/tools/installer.ps1 passes Stage, Output, Architecture and Version.
#define Scheme "com.forresttechnologies.drover.client"

[Setup]
; Never reuse the retired app's id. Its installer would then replace this one.
AppId={{633B6187-BB72-4793-ADFD-AC8832993956}
AppName=DroverHand
AppVersion={#Version}
AppPublisher=Forrest Technologies
AppPublisherURL=https://github.com/Forrest-Technologies/droverhand
VersionInfoVersion={#Version}
DefaultDirName={autopf}\DroverHand
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.17763
#if Architecture == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
#else
; An ARM64 computer gets the ARM64 build, never this one under emulation.
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
#endif
OutputDir={#Output}
OutputBaseFilename=DroverHand-Windows-{#Architecture}
SetupIconFile={#Stage}\..\..\app\DroverHand\DroverHand.ico
UninstallDisplayIcon={app}\DroverHand.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
AppMutex=Local\DroverHandWindowsApp
CloseApplications=yes
RestartApplications=no

[Messages]
OnlyOnTheseArchitectures=This download is for a different kind of Windows computer.%n%nGet the other DroverHand download: ARM64 for Windows on Arm, x64 for every other computer.
SetupAppRunningError=DroverHand is open.%n%nClose its window. If its icon is still beside the clock, right-click the icon and choose Quit DroverHand. Then choose OK to continue, or Cancel to exit.
UninstallAppRunningError=DroverHand is open.%n%nClose its window. If its icon is still beside the clock, right-click the icon and choose Quit DroverHand. Then choose OK to continue, or Cancel to exit.

[Tasks]
Name: desktop; Description: "Add a desktop shortcut"; Flags: unchecked

[InstallDelete]
; Files that an older version shipped must not stay beside the new ones.
Type: filesandordirs; Name: "{app}\Desktop"
Type: filesandordirs; Name: "{app}\Bundle"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\DroverHand"; Filename: "{app}\DroverHand.exe"
Name: "{autodesktop}\DroverHand"; Filename: "{app}\DroverHand.exe"; Tasks: desktop
Name: "{usersendto}\DroverHand"; Filename: "{app}\DroverHand.exe"

[Registry]
Root: HKCU; Subkey: "Software\Classes\{#Scheme}"; ValueType: string; ValueData: "URL:DroverHand"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\{#Scheme}"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\{#Scheme}\DefaultIcon"; ValueType: string; ValueData: "{app}\DroverHand.exe,0"
Root: HKCU; Subkey: "Software\Classes\{#Scheme}\shell\open\command"; ValueType: string; ValueData: """{app}\DroverHand.exe"" ""%1"""
; The app adds this entry when a person turns on its notifications.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "DroverHand"; ValueType: none; Flags: dontcreatekey uninsdeletevalue
Root: HKCU; Subkey: "Software\Forrest Technologies\DroverHand"; Flags: dontcreatekey uninsdeletekey

[UninstallDelete]
; The sign-in, the pairing and temporary copies. Nothing a person saved is kept there.
Type: filesandordirs; Name: "{localappdata}\DroverHand"

[Run]
Filename: "{app}\DroverHand.exe"; Description: "Open DroverHand"; Flags: nowait postinstall skipifsilent
