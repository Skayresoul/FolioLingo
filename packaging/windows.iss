[Setup]
AppId={{1D8C2399-FFB0-4042-955C-5925383E2369}
AppName=FolioLingo
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\FolioLingo
DisableDirPage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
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
en.PythonTask=Download PDF, OCR and web dependencies with pip (requires 64-bit Python 3.11+)
ru.PythonTask=Скачать зависимости для PDF, OCR и веб-версии через pip (нужен Python 3.11+ x64)
en.PythonProgress=Setting up a private Python environment. This may take several minutes.
ru.PythonProgress=Настройка отдельного окружения Python. Это может занять несколько минут.
en.PythonFail=The Windows app was installed, but Python setup failed. Install 64-bit Python 3.11+ with pip and retry Setup-Python.cmd from the application folder.
ru.PythonFail=Приложение установлено. Для PDF, OCR и веб-версии поставьте Python 3.11+ x64 с pip и повторно запустите Setup-Python.cmd из папки приложения.

[Tasks]
Name: "python"; Description: "{cm:PythonTask}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

#ifndef ExtractTest
[Icons]
Name: "{userprograms}\FolioLingo\FolioLingo"; Filename: "{app}\FolioLingo.exe"; WorkingDir: "{app}"
Name: "{userprograms}\FolioLingo\FolioLingo Web"; Filename: "{app}\Web.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\FolioLingo.exe"
Name: "{userprograms}\FolioLingo\Setup Python"; Filename: "{app}\Setup-Python.cmd"; WorkingDir: "{app}"
Name: "{userdesktop}\FolioLingo"; Filename: "{app}\FolioLingo.exe"; WorkingDir: "{app}"; Tasks: desktopicon
#endif

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  ShowMode: Integer;
  OK: Boolean;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('python') then
  begin
    WizardForm.StatusLabel.Caption := CustomMessage('PythonProgress');
    if WizardSilent then ShowMode := SW_HIDE else ShowMode := SW_SHOW;
    OK := Exec(ExpandConstant('{cmd}'), '/D /C "set FOLIOLINGO_SETUP_BATCH=1&&Setup-Python.cmd"',
               ExpandConstant('{app}'), ShowMode, ewWaitUntilTerminated, Code);
    if (not OK) or (Code <> 0) then
      SuppressibleMsgBox(CustomMessage('PythonFail'), mbError, MB_OK, IDOK);
  end;
end;
