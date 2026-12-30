Unicode true
RequestExecutionLevel user
Name "AI Usage Tracker ${VERSION} (x64)"
OutFile "setup.exe"
CRCCheck force
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

!macro apply mode
  SetOutPath "$PLUGINSDIR"
  File "nsis_apply.exe"
  IfErrors failed
  ExecWait '"$PLUGINSDIR\nsis_apply.exe" ${mode} ${VERSION}' $0
  IfErrors failed
  StrCmp $0 0 done
  failed:
    SetErrorLevel 2
    MessageBox MB_ICONSTOP "Cannot ${mode} AI Usage Tracker. Close the app and check for conflicting or modified files." /SD IDOK
    Abort
  done:
!macroend

Section
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\payload"
  File /r "..\freeze\dist\AI Usage Tracker\*"
  SetOutPath "$PLUGINSDIR\payload"
  File "files.sha256"
  WriteUninstaller "$PLUGINSDIR\payload\Uninstall.exe"
  SetShellVarContext current
  StrCpy $OUTDIR "$LOCALAPPDATA\Programs\AI Usage Tracker"
  CreateShortcut "$PLUGINSDIR\app.lnk" "$LOCALAPPDATA\Programs\AI Usage Tracker\AI Usage Tracker.exe"
  IfErrors failed
  !insertmacro apply install
SectionEnd

Section "Uninstall"
  InitPluginsDir
  !insertmacro apply uninstall
SectionEnd
