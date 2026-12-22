' Starts the JARVIS app with Windows, minimised in the taskbar. Closing its window turns everything off.
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
repoDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = repoDir
WshShell.Run """" & repoDir & "\venv\Scripts\pythonw.exe"" jarvis_app.py --minimised", 7, False
