; Dispatcher for X-Plane 12 - Windows installer (NSIS 3, Modern UI 2). Built by build_release.py:
;   makensis -DVERSION=1.0.0 -DPKG=<folder with the Windows package> -DOUT=<Setup.exe> installer/Dispatcher.nsi
; The installer only unpacks the package and starts its own setup.py (the same code as Install in the zip): that
; copies the program to %LOCALAPPDATA%\Programs\Dispatcher, makes the shortcuts and the entry in Settings > Apps.
; No administrator rights. X-Plane is found, and the plugin installed, by Dispatcher itself at its first start.
Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma
!include "MUI2.nsh"
!include "LogicLib.nsh"

Name "Dispatcher"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\Dispatcher"
BrandingText "Dispatcher ${VERSION}"
ShowInstDetails nevershow
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Dispatcher"
VIAddVersionKey "FileDescription" "Dispatcher for X-Plane 12 - Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Not affiliated with any airline"

!define MUI_ICON "..\Dispatcher.ico"
!define MUI_BGCOLOR "1A1B1A"
!define MUI_TEXTCOLOR "ECEAE4"
!define MUI_WELCOMEFINISHPAGE_BITMAP "welcome.bmp"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "header.bmp"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "Dispatcher"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW WelcomeShow
!define MUI_WELCOMEPAGE_TEXT "An airline dispatch office for X-Plane 12: dispatch releases, SimBrief filing, flight following, company messages, taxi and route maps and a logbook.$\r$\n$\r$\nCanadian edition: the flights are on a Canadian airline network, with the A330-300, A321, A321XLR and Dash 8-400.$\r$\n$\r$\nSetup installs Dispatcher for your Windows user. It needs no administrator rights and changes nothing in X-Plane now.$\r$\n$\r$\nWhen you start Dispatcher the first time, it finds X-Plane 12, puts its plugin there while X-Plane is closed, and opens Set up for your pilot name, SimBrief and Hoppie.$\r$\n$\r$\nClick Next to choose your shortcuts."
!insertmacro MUI_PAGE_WELCOME
Page custom OptionsPage OptionsLeave

!define MUI_PAGE_HEADER_TEXT "Installing"
!define MUI_PAGE_HEADER_SUBTEXT "This takes about a minute."
!insertmacro MUI_PAGE_INSTFILES

!define MUI_FINISHPAGE_TITLE "Dispatcher is installed"
!define MUI_FINISHPAGE_TEXT "It is in:$\r$\n$INSTDIR$\r$\n$\r$\nFirst start: the Set up window lists six short steps. X-Plane and the plugin are done for you.$\r$\n$\r$\nTo keep it on the taskbar: start Dispatcher, right-click its icon on the taskbar, Pin to taskbar.$\r$\n$\r$\nTo remove it later: Windows Settings, Apps, Installed apps, Dispatcher, Uninstall."
!define MUI_FINISHPAGE_RUN "$INSTDIR\Dispatcher.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Start Dispatcher now"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_LANGUAGE "English"

Var Photo
Var OptDesk
Var OptStart
Var ChkDesk
Var ChkStart
Var Args

Function .onInit
  StrCpy $OptDesk ${BST_CHECKED}
  StrCpy $OptStart ${BST_CHECKED}
FunctionEnd

Function OptionsPage
  !insertmacro MUI_HEADER_TEXT "Where it goes" "The folder, your shortcuts, and how to remove it."
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 10u "Dispatcher is installed for your Windows user in this folder:"
  Pop $0
  ${NSD_CreateText} 0 12u 100% 12u "$INSTDIR"
  Pop $0
  SendMessage $0 ${EM_SETREADONLY} 1 0
  ${NSD_CreateLabel} 0 32u 100% 10u "Shortcuts:"
  Pop $0
  ${NSD_CreateCheckbox} 8u 44u 95% 11u "On the Desktop"
  Pop $ChkDesk
  ${NSD_SetState} $ChkDesk $OptDesk
  ${NSD_CreateCheckbox} 8u 57u 95% 11u "In the Start menu"
  Pop $ChkStart
  ${NSD_SetState} $ChkStart $OptStart
  ${NSD_CreateLabel} 0 74u 100% 20u "Taskbar: Windows lets only you pin a program there. Start Dispatcher, right-click its icon on the taskbar and choose Pin to taskbar."
  Pop $0
  ${NSD_CreateLabel} 0 98u 100% 20u "To remove Dispatcher later: Windows Settings, Apps, Installed apps, Dispatcher, Uninstall. Your logbook and settings stay in $LOCALAPPDATA\Dispatcher."
  Pop $0
  ${NSD_CreateLabel} 0 122u 100% 10u "Updating? Your logbook and settings are kept."
  Pop $0
  nsDialogs::Show
FunctionEnd

Function OptionsLeave
  ${NSD_GetState} $ChkDesk $OptDesk
  ${NSD_GetState} $ChkStart $OptStart
FunctionEnd

; The photographs are shipped in seven sizes; the one that fits this screen's scaling is shown, so it stays sharp
; on high-resolution displays and is never blown up.
!macro SharpPhoto CTRL NAME
  System::Call '*(i, i, i, i) p .r1'
  System::Call 'user32::GetClientRect(p ${CTRL}, p r1)'
  System::Call '*$1(i, i, i, i .r3)'
  System::Free $1
  StrCpy $4 "300"
  ${If} $3 <= 785
    StrCpy $4 "250"
  ${EndIf}
  ${If} $3 <= 628
    StrCpy $4 "200"
  ${EndIf}
  ${If} $3 <= 550
    StrCpy $4 "175"
  ${EndIf}
  ${If} $3 <= 471
    StrCpy $4 "150"
  ${EndIf}
  ${If} $3 <= 393
    StrCpy $4 "125"
  ${EndIf}
  ${If} $3 > 314
    File "/oname=$PLUGINSDIR\${NAME}_125.bmp" "${NAME}_125.bmp"
    File "/oname=$PLUGINSDIR\${NAME}_150.bmp" "${NAME}_150.bmp"
    File "/oname=$PLUGINSDIR\${NAME}_175.bmp" "${NAME}_175.bmp"
    File "/oname=$PLUGINSDIR\${NAME}_200.bmp" "${NAME}_200.bmp"
    File "/oname=$PLUGINSDIR\${NAME}_250.bmp" "${NAME}_250.bmp"
    File "/oname=$PLUGINSDIR\${NAME}_300.bmp" "${NAME}_300.bmp"
    ${NSD_SetStretchedImage} ${CTRL} "$PLUGINSDIR\${NAME}_$4.bmp" $Photo
  ${Else}
    File "/oname=$PLUGINSDIR\${NAME}_100.bmp" "${NAME}.bmp"
    ${NSD_SetStretchedImage} ${CTRL} "$PLUGINSDIR\${NAME}_100.bmp" $Photo
  ${EndIf}
!macroend

Function WelcomeShow
  !insertmacro SharpPhoto $mui.WelcomePage.Image "welcome"
FunctionEnd

Function FinishShow
  !insertmacro SharpPhoto $mui.FinishPage.Image "finish"
  ; a themed checkbox ignores its text colour: draw this one unthemed so it is readable on the dark page
  System::Call 'uxtheme::SetWindowTheme(p $mui.FinishPage.Run, w " ", w " ")'
  SetCtlColors $mui.FinishPage.Run "${MUI_TEXTCOLOR}" "${MUI_BGCOLOR}"
FunctionEnd

Section "Dispatcher"
  ; Dispatcher open (an update): ask to close it, instead of failing later
  open_check:
  System::Call 'kernel32::OpenMutexW(i 0x00100000, i 0, w "Local\Dispatcher.SingleInstance") p .r0'
  ${If} $0 != 0
    System::Call 'kernel32::CloseHandle(p r0)'
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Dispatcher is open.$\r$\n$\r$\nClose its window, then click Retry." IDRETRY open_check
    Abort "Not installed: Dispatcher is open."
  ${EndIf}
  StrCpy $Args "install"
  ${If} $OptDesk != ${BST_CHECKED}
    StrCpy $Args "$Args desktop=0"
  ${EndIf}
  ${If} $OptStart != ${BST_CHECKED}
    StrCpy $Args "$Args start=0"
  ${EndIf}
  SetDetailsPrint textonly
  DetailPrint "Unpacking ..."
  SetDetailsPrint none
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\pkg"
  File /r "${PKG}/*.*"
  SetDetailsPrint textonly
  DetailPrint "Installing Dispatcher ..."
  SetDetailsPrint none
  SetOutPath "$PLUGINSDIR"
  nsExec::ExecToStack '"$PLUGINSDIR\pkg\runtime\python.exe" "$PLUGINSDIR\pkg\setup.py" $Args'
  Pop $0
  Pop $1
  ${If} $0 != "0"
    ${If} $0 == "error"
      StrCpy $1 "Windows could not start the installer's own Python (runtime\python.exe). An antivirus program may have blocked it."
    ${EndIf}
    MessageBox MB_OK|MB_ICONSTOP "Dispatcher was not installed.$\r$\n$\r$\n$1"
    SetDetailsPrint textonly
    DetailPrint "Not installed."
    Abort "Not installed."
  ${EndIf}
  SetOutPath "$INSTDIR"            ; "Start Dispatcher now" starts it in its own folder, and the unpacked copy in TEMP can be removed
  SetDetailsPrint textonly
  DetailPrint "Done."
SectionEnd
