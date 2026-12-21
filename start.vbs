' Starts the calendar server hidden and opens the desktop window. Double-click this file.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
shell.Run "pythonw """ & folder & "\desktop.py""", 0, False
