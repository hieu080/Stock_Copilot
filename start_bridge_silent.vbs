' ==============================================================================
' STOCK COPILOT - SILENT AI HOST BRIDGE RUNNER
' Launches stock_ai_bridge.ps1 in background without popup console
' ==============================================================================

Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
currentDir = fso.GetParentFolderName(WScript.ScriptFullName)
bridgeScript = currentDir & "\engine\stock_ai_bridge.ps1"

WshShell.Run "powershell.exe -ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -File """ & bridgeScript & """", 0, False
