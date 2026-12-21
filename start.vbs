' Starts the calendar server hidden. Double-click this file to start it.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
shell.Run "pythonw """ & folder & "\server.py"" --http", 0, False
