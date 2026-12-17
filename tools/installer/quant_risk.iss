; quant_risk — instalator Windows per utilizator (Inno Setup 6), misiunea 25, OPȚIONAL și NECOMPILAT.
;
; Ce face: copiază pachetul dezarhivat (START_AICI.bat + program\) într-o cale scurtă a utilizatorului
; ({userpf} = %LOCALAPPDATA%\Programs), fără drepturi de administrator; rulează o dată START_AICI.bat --install-only
; (Python 3.12 + pachetele, în folderul programului, cu fereastra lui obișnuită); creează scurtăturile „quant_risk”
; (meniul Start; Desktop doar dacă bifezi) spre lansatorul fără consolă; dezinstalarea scoate programul, mediul și
; scurtăturile, dar PĂSTREAZĂ folderul „data” (lista, profilele, rapoartele) — îl ștergi de mână dacă vrei.
;
; Nu e folosit de pachetul de pilot (care rămâne zip + START_AICI.bat). Înainte de folosire: vezi lista „Ce trebuie
; verificat” din raportul misiunii 25 (compilare, semnare, SmartScreen, o mașină curată, dezinstalare, căi lungi).
;
; Compilare (după `python tools/make_dist.py --pilot --unpacked dist\pkg`):
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" tools\installer\quant_risk.iss
; Sursa (PackageDir) se poate schimba din linia de comandă: ISCC /DPackageDir=D:\cale\quant_risk_0.9.5 …

#define AppName "quant_risk"
#define AppVersion "0.9.5"
#ifndef PackageDir
  #define PackageDir "..\..\dist\pkg\quant_risk_" + AppVersion
#endif

[Setup]
; AppId fix: același la fiecare versiune (actualizarea înlocuiește instalarea, nu face una nouă)
AppId={{174C4C21-930B-42E1-B079-B3195C065F2A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
DefaultDirName={userpf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; per utilizator: fără drepturi de administrator, fără scrieri în Program Files sau HKLM
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=..\..\assets\quant_risk.ico
UninstallDisplayIcon={app}\program\assets\quant_risk.ico
UninstallDisplayName={#AppName} {#AppVersion}
OutputDir=..\..\dist
OutputBaseFilename=quant_risk_{#AppVersion}_setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; calea scurtă contează: fișierele instalate de uv pot depăși 260 de caractere sub o cale lungă (installer.MAX_APP_PATH)
AllowNetworkDrive=no
CloseApplications=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
; Româna nu e în distribuția oficială Inno Setup: fișierul Romanian.isl se ia din traducerile neoficiale
; (https://jrsoftware.org/files/istrans/) și se pune lângă acest script, apoi se scoate „;” de pe rândul de mai jos.
; Name: "ro"; MessagesFile: "Romanian.isl"

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut / Scurtătură pe Desktop"; Flags: unchecked

[Files]
Source: "{#PackageDir}\START_AICI.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PackageDir}\CITESTE_ma.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PackageDir}\program\*"; DestDir: "{app}\program"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; aceleași ținte ca scurtăturile create din aplicație (shortcuts.py): lansatorul fără consolă, cu sigla
Name: "{userprograms}\{#AppName}"; Filename: "{app}\program\.venv\Scripts\pythonw.exe"; \
  Parameters: """{app}\program\tools\launcher.py"""; WorkingDir: "{app}\program"; \
  IconFilename: "{app}\program\assets\quant_risk.ico"; Comment: "{#AppName}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\program\.venv\Scripts\pythonw.exe"; \
  Parameters: """{app}\program\tools\launcher.py"""; WorkingDir: "{app}\program"; \
  IconFilename: "{app}\program\assets\quant_risk.ico"; Comment: "{#AppName}"; Tasks: desktopicon

[Run]
; instalarea pachetelor: aceeași cale ca la dublu-click pe START_AICI.bat (fereastra ei arată progresul)
; misiunea 30: QR_ENV_INSIDE=1 = mediul în {app}\program\.venv (scurtăturile de mai sus duc acolo; {userpf} e scurt)
Filename: "{cmd}"; Parameters: "/c set QR_ENV_INSIDE=1&& ""{app}\START_AICI.bat"" --install-only"; WorkingDir: "{app}"; \
  StatusMsg: "Python 3.12 and packages (2-10 minutes) / Python 3.12 si pachetele (2-10 minute)..."; \
  Flags: waituntilterminated
Filename: "{app}\program\.venv\Scripts\pythonw.exe"; Parameters: """{app}\program\tools\launcher.py"""; \
  WorkingDir: "{app}\program"; Description: "Start quant_risk / Porneste quant_risk"; \
  Flags: postinstall nowait skipifsilent unchecked

[UninstallDelete]
; ce a creat START_AICI.bat după instalare (mediul, Python-ul descărcat, cache-ul uv); „data” rămâne
Type: filesandordirs; Name: "{app}\program\.venv"
Type: filesandordirs; Name: "{app}\program\.python"
Type: filesandordirs; Name: "{app}\program\.uv-cache"
Type: filesandordirs; Name: "{app}\program\__pycache__"
Type: files; Name: "{app}\doctor.txt"

[Code]
// Calea programului trebuie să fie scurtă (fără căi lungi în Windows): aceeași limită ca installer.MAX_APP_PATH.
function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and (Length(ExpandConstant('{app}') + '\program') > 105) then
  begin
    MsgBox('The folder path is too long (over 105 characters with \program). Choose a shorter folder.' + #13#10 +
           'Calea folderului e prea lunga (peste 105 de caractere cu \program). Alege un folder mai scurt.',
           mbError, MB_OK);
    Result := False;
  end;
end;
