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
  StrCmp $0 3 0 failed
    SetErrorLevel 3
    DetailPrint "Completed with cleanup warnings. Check $LOCALAPPDATA\Programs for the cleanup report."
    MessageBox MB_ICONEXCLAMATION "AI Usage Tracker ${mode} completed. Some backup files or folders remain. Close apps using them, then check $LOCALAPPDATA\Programs for the latest AI Usage Tracker-cleanup report. Remove only listed backups and empty folders. If no report was saved, leave the files in place and contact support." /SD IDOK
    Goto done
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
