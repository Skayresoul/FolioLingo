[Setup]
AppId={{1D8C2399-FFB0-4042-955C-5925383E2369}
AppName=FolioLingo
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\FolioLingo
DisableDirPage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\FolioLingo.exe
OutputBaseFilename=FolioLingo-{#Version}-Windows-x64-Setup
#ifdef ExtractTest
Uninstallable=no
CreateUninstallRegKey=no
UsePreviousAppDir=no
UsePreviousLanguage=no
UsePreviousTasks=no
#endif

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
en.FirstRun=Open FolioLingo and download the components needed for first use (about 3 GB)
ru.FirstRun=Открыть FolioLingo и загрузить компоненты для первого запуска (около 3 ГБ)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

#ifndef ExtractTest
[Icons]
Name: "{userprograms}\FolioLingo\FolioLingo"; Filename: "{app}\FolioLingo.exe"; WorkingDir: "{app}"
Name: "{userprograms}\FolioLingo\FolioLingo Web"; Filename: "{app}\Web.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\FolioLingo.exe"
Name: "{userdesktop}\FolioLingo"; Filename: "{app}\FolioLingo.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\FolioLingo.exe"; WorkingDir: "{app}"; Description: "{cm:FirstRun}"; Flags: postinstall nowait skipifsilent
#endif
