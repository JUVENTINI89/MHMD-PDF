; MHMD — برنامج التثبيت (Inno Setup 6)
; يُبنى تلقائياً في GitHub Actions، أو: ISCC /DMyVersion=x.y.z MHMD.iss بعد PyInstaller
;
; - يثبّت للمستخدم الحالي فقط: لا يحتاج صلاحيات مدير (مناسب لأجهزة العمل).
; - اختصار على سطح المكتب وفي قائمة ابدأ، ويُحذف من «التطبيقات» مثل أي برنامج.
; - يسجّل MHMD لفتح ملفات PDF (يظهر في «فتح باستخدام» والتطبيقات الافتراضية).
; - بيانات المستخدم (التواقيع، الإعدادات، آخر الملفات) لا تُحذف عند إلغاء التثبيت.

#ifndef MyVersion
  #define MyVersion "2.1.1"
#endif

#define OutName "MHMD-Setup-" + MyVersion

[Setup]
AppId={{B1D0A6F4-93C7-4E52-8A6B-2F7C41E95D13}
AppName=MHMD PDF
AppVersion={#MyVersion}
AppVerName=MHMD PDF {#MyVersion}
AppPublisher=MHMD
LicenseFile=LICENSE
VersionInfoVersion={#MyVersion}
DefaultDirName={localappdata}\Programs\MHMD PDF
DefaultGroupName=MHMD
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename={#OutName}
SetupIconFile=MHMD.ico
UninstallDisplayIcon={app}\MHMD.exe
UninstallDisplayName=MHMD PDF
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
ShowLanguageDialog=no
LanguageDetectionMethod=none

#define HaveArabic FileExists(AddBackslash(CompilerPath) + "Languages\Arabic.isl")

[Languages]
#if HaveArabic
Name: "ar"; MessagesFile: "compiler:Languages\Arabic.isl"
#endif
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
#if HaveArabic
ar.TaskDesktop=اختصار على سطح المكتب
ar.TaskPdf=فتح ملفات PDF بهذا البرنامج
ar.RunApp=تشغيل MHMD الآن
#endif
en.TaskDesktop=Desktop shortcut
en.TaskPdf=Open PDF files with MHMD
en.RunApp=Start MHMD now

[Tasks]
Name: "desktopicon"; Description: "{cm:TaskDesktop}"
Name: "pdfassoc"; Description: "{cm:TaskPdf}"


[Files]
Source: "dist\MHMD\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\MHMD PDF"; Filename: "{app}\MHMD.exe"; Comment: "قارئ ومحرر PDF عربي"
Name: "{userdesktop}\MHMD PDF"; Filename: "{app}\MHMD.exe"; Tasks: desktopicon; Comment: "قارئ ومحرر PDF عربي"

[Registry]
; نفس تسجيل winreg_assoc.py (الإعدادات ← اجعله البرنامج الافتراضي)
Root: HKCU; Subkey: "Software\Classes\MHMD.PDF"; ValueType: string; ValueData: "مستند PDF"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\MHMD.PDF"; ValueType: string; ValueName: "FriendlyTypeName"; ValueData: "مستند PDF"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\MHMD.PDF\DefaultIcon"; ValueType: string; ValueData: "{app}\MHMD.exe,0"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\MHMD.PDF\shell\open"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "MHMD"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\MHMD.PDF\shell\open\command"; ValueType: string; ValueData: """{app}\MHMD.exe"" ""%1"""; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "MHMD.PDF"; ValueData: ""; Flags: uninsdeletevalue; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\Applications\MHMD.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\Classes\Applications\MHMD.exe\shell\open\command"; ValueType: string; ValueData: """{app}\MHMD.exe"" ""%1"""; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\MHMD\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "MHMD"; Flags: uninsdeletekey; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\MHMD\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "قارئ ومحرر PDF عربي، وتحويل إلى Word و Excel"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\MHMD\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "MHMD.PDF"; Tasks: pdfassoc
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "MHMD"; ValueData: "Software\MHMD\Capabilities"; Flags: uninsdeletevalue; Tasks: pdfassoc

[Run]
Filename: "{app}\MHMD.exe"; Description: "{cm:RunApp}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
