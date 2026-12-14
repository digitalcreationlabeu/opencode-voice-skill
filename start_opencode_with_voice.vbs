Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = dir
WshShell.Run "pythonw """ & dir & "\bridge.py"" listen --mode ptt", 0, False
WshShell.Run """" & WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\ai.opencode.desktop\OpenCode.exe""", 1, False
