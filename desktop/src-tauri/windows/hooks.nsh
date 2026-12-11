; NSIS hooks for NexusBro Windows installer/updater.
; Prevents "Failed to kill NexusBro. Please close it first then try again"
; caused by the race between tauri-plugin-updater's ShellExecuteW + exit(0)
; and Tauri's RestartManager RmShutdown check in utils.nsh.

!macro _NexusBroWaitAppExit ID
  Push $0
  Push $1
  Push $2
  Push $3
  Push $R0
  Push $R9

  ${If} $UpdateMode = 1
  ${OrIf} $PassiveMode = 1
  ${OrIf} ${Silent}
    ${If} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
      !insertmacro RestartManager_StartSession $R0
      ${If} $R0 != ""
        !insertmacro RestartManager_RegisterFile $R0 "$INSTDIR\${MAINBINARYNAME}.exe"
        ${If} $0 = 0
          ; Phase 1: give the updating parent process (and WebView2/CEF teardown)
          ; up to 8 seconds (32 * 250ms) to finish exiting cleanly on its own.
          StrCpy $R9 32
          _nb_wait_clean_${ID}:
            System::Call 'RSTRTMGR::RmGetList(p R0, *i .r1, *i .r2, p 0, *i .r3) i .r0'
            ${If} $0 <> ${ERROR_MORE_DATA}
              Goto _nb_wait_done_${ID}
            ${EndIf}
            IntOp $R9 $R9 - 1
            ${If} $R9 = 0
              Goto _nb_wait_force_${ID}
            ${EndIf}
            Sleep 250
            Goto _nb_wait_clean_${ID}

          _nb_wait_force_${ID}:
            ; Phase 2: if a nexusbro.exe instance is still locking the target
            ; binary after 8s, terminate the current user's nexusbro.exe tree
            ; and wait up to 5 seconds (20 * 250ms) for handles to release.
            DetailPrint "Waiting for ${PRODUCTNAME} to close..."
            nsExec::ExecToStack '"$SYSDIR\taskkill.exe" /F /T /IM "${MAINBINARYNAME}.exe"'
            Pop $0
            Pop $1
            Sleep 250
            StrCpy $R9 20
          _nb_wait_after_kill_${ID}:
            System::Call 'RSTRTMGR::RmGetList(p R0, *i .r1, *i .r2, p 0, *i .r3) i .r0'
            ${If} $0 <> ${ERROR_MORE_DATA}
              Goto _nb_wait_done_${ID}
            ${EndIf}
            IntOp $R9 $R9 - 1
            ${If} $R9 = 0
              Goto _nb_wait_done_${ID}
            ${EndIf}
            Sleep 250
            Goto _nb_wait_after_kill_${ID}

          _nb_wait_done_${ID}:
        ${EndIf}
        !insertmacro RestartManager_EndSession $R0
      ${EndIf}
    ${EndIf}
  ${EndIf}

  Pop $R9
  Pop $R0
  Pop $3
  Pop $2
  Pop $1
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro _NexusBroWaitAppExit preinstall
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro _NexusBroWaitAppExit preuninstall
!macroend
