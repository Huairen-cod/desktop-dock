' Desktop Dock - silent launcher (double click to start)
Option Explicit
Dim fso, sh, base, script, rc
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
script = base & "\desktop_dock.py"

' Prefer the Python that actually ships tkinter (3.12 on this machine)
On Error Resume Next
rc = sh.Run("py -3.12 -c ""import tkinter""", 0, True)
If Err.Number <> 0 Then
    Err.Clear
    rc = 1
End If
On Error GoTo 0

If rc = 0 Then
    sh.Run "pyw -3.12 """ & script & """", 0, False
Else
    sh.Run "pythonw """ & script & """", 0, False
End If
