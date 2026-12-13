; Dispatcher for X-Plane 12 - Windows installer (NSIS 3, Modern UI 2). Built by build_release.py:
;   makensis -DVERSION=3.1.0 -DPKG=<folder with the Windows package> -DOUT=<Setup.exe> installer/Dispatcher.nsi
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

!define MUI_WELCOMEPAGE_TITLE "Dispatcher ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Dispatch releases, SimBrief filing, flight following, company messages, taxi and route maps and a logbook for X-Plane 12.$\r$\n$\r$\nSetup installs Dispatcher for your Windows user. It needs no administrator rights and changes nothing in X-Plane now.$\r$\n$\r$\nAt its first start Dispatcher finds X-Plane 12, installs its plugin there while X-Plane is closed, and opens Set up for your pilot name, SimBrief and Hoppie.$\r$\n$\r$\nClose Dispatcher first if it is open. Your logbook and settings are kept."
!insertmacro MUI_PAGE_WELCOME

!define MUI_PAGE_HEADER_TEXT "Installing"
!define MUI_PAGE_HEADER_SUBTEXT "This takes about a minute."
!insertmacro MUI_PAGE_INSTFILES

!define MUI_FINISHPAGE_TITLE "Dispatcher is installed"
!define MUI_FINISHPAGE_TEXT "Start it from the Desktop or the Start menu.$\r$\n$\r$\nFirst start: the Set up window lists six short steps. X-Plane and the plugin are done for you.$\r$\n$\r$\nTo remove Dispatcher later: Windows Settings, Apps, Dispatcher, Uninstall."
!define MUI_FINISHPAGE_RUN "$INSTDIR\Dispatcher.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Start Dispatcher now"
!define MUI_PAGE_CUSTOMFUNCTION_SHOW FinishShow
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_LANGUAGE "English"

Var Photo

Function FinishShow
  ; the second photograph on the last page
  File "/oname=$PLUGINSDIR\finish.bmp" "finish.bmp"
  ${NSD_SetStretchedImage} $mui.FinishPage.Image "$PLUGINSDIR\finish.bmp" $Photo
  ; a themed checkbox ignores its text colour: draw this one unthemed so it is readable on the dark page
  System::Call 'uxtheme::SetWindowTheme(p $mui.FinishPage.Run, w " ", w " ")'
  SetCtlColors $mui.FinishPage.Run "${MUI_TEXTCOLOR}" "${MUI_BGCOLOR}"
FunctionEnd

Section "Dispatcher"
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
  nsExec::ExecToStack '"$PLUGINSDIR\pkg\runtime\python.exe" "$PLUGINSDIR\pkg\setup.py" install'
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
  SetDetailsPrint textonly
  DetailPrint "Done."
SectionEnd
