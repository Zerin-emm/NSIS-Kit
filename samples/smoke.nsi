; =====================================================================
;  smoke.nsi -- minimal NSIS package for NSIS-Kit CI assertions
;
;  Why this exists:
;    CI must assert that the built 7zz can decompile [NSIS].nsi.
;    That needs a real NSIS package. External samples change or disappear,
;    so this tiny one is compiled from source and kept in the repo.
;
;  Build:
;    makensis /V2 smoke.nsi
;  Output:
;    smoke-setup.exe  (~40 KB, Unicode + LZMA solid)
;
;  Keep this file ASCII-only: NSIS rejects UTF-8 without BOM.
; =====================================================================
Unicode true
SetCompressor /SOLID lzma
SetCompressorDictSize 8

Name "NSIS-Kit Smoke Test"
Caption "NSIS-Kit Smoke Test"
OutFile "smoke-setup.exe"
InstallDir "$TEMP\nsis-kit-smoke"
RequestExecutionLevel user

VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName"     "NSIS-Kit Smoke Test"
VIAddVersionKey "FileDescription" "Minimal NSIS package for CI assertions"
VIAddVersionKey "FileVersion"     "1.0.0.0"

Section "Payload" SecPayload
  SetOutPath "$INSTDIR"
  File "smoke-payload.txt"
SectionEnd

Section "Uninstall"
  Delete "$INSTDIR\smoke-payload.txt"
  RMDir  "$INSTDIR"
SectionEnd
