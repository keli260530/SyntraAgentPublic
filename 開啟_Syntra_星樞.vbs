' Syntra silent launcher (no console window).
' NOTE: keep this file pure ASCII. Windows Script Host reads .vbs files in the
' system ANSI code page, so UTF-8 Chinese text here breaks on some Windows
' language editions. Chinese UI text is written as \uXXXX and decoded by U().
Option Explicit

Dim WshShell, fso, currentDir, localappdata, pythonwPath, appScript
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
currentDir = fso.GetParentFolderName(WScript.ScriptFullName)
localappdata = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%")
appScript = currentDir & "\desktop_app.py"

' Decode "\uXXXX" and "\n" escapes into a Unicode string.
Function U(s)
    Dim i, out, ch
    out = ""
    i = 1
    Do While i <= Len(s)
        ch = Mid(s, i, 1)
        If ch = "\" And Mid(s, i + 1, 1) = "u" Then
            out = out & ChrW(CLng("&H" & Mid(s, i + 2, 4)))
            i = i + 6
        ElseIf ch = "\" And Mid(s, i + 1, 1) = "n" Then
            out = out & vbCrLf
            i = i + 2
        Else
            out = out & ch
            i = i + 1
        End If
    Loop
    U = out
End Function

' Highest-version pythonw.exe under a folder such as ...\Programs\Python\Python3xx.
Function FindInPythonRoot(rootPath)
    Dim root, subFolder, best, bestVer, ver
    FindInPythonRoot = ""
    If Not fso.FolderExists(rootPath) Then Exit Function
    Set root = fso.GetFolder(rootPath)
    bestVer = -1
    For Each subFolder In root.SubFolders
        If fso.FileExists(subFolder.Path & "\pythonw.exe") Then
            ver = VersionOf(subFolder.Name)
            If ver > bestVer Then
                bestVer = ver
                best = subFolder.Path & "\pythonw.exe"
            End If
        End If
    Next
    If bestVer >= 9 Then FindInPythonRoot = best
End Function

' "Python311" -> 11, "Python39" -> 9 (the 3.x minor version), else -1.
Function VersionOf(name)
    Dim digits, i, ch
    digits = ""
    For i = 1 To Len(name)
        ch = Mid(name, i, 1)
        If ch >= "0" And ch <= "9" Then digits = digits & ch
    Next
    VersionOf = -1
    If Len(digits) >= 2 And Left(digits, 1) = "3" Then VersionOf = CLng(Mid(digits, 2))
End Function

' pythonw.exe found on PATH (skips the Microsoft Store stub in WindowsApps).
Function FindOnPath()
    Dim dirs, d, p
    FindOnPath = ""
    dirs = Split(WshShell.ExpandEnvironmentStrings("%PATH%"), ";")
    For Each d In dirs
        d = Trim(d)
        If d <> "" And InStr(1, d, "WindowsApps", vbTextCompare) = 0 Then
            p = fso.BuildPath(d, "pythonw.exe")
            If fso.FileExists(p) Then
                FindOnPath = p
                Exit Function
            End If
        End If
    Next
End Function

' Packaged build: run the bundled exe directly.
If fso.FileExists(currentDir & "\Syntra.exe") And fso.FileExists(currentDir & "\runtime\Syntra.exe") Then
    WshShell.Run """" & currentDir & "\Syntra.exe""", 0, False
    WScript.Quit 0
End If

pythonwPath = ""
If fso.FileExists(currentDir & "\.venv\Scripts\pythonw.exe") Then
    pythonwPath = currentDir & "\.venv\Scripts\pythonw.exe"
ElseIf fso.FileExists(currentDir & "\runtime\Syntra.exe") Then
    pythonwPath = currentDir & "\runtime\Syntra.exe"
ElseIf fso.FileExists(currentDir & "\runtime\pythonw.exe") Then
    pythonwPath = currentDir & "\runtime\pythonw.exe"
End If
If pythonwPath = "" Then pythonwPath = FindInPythonRoot(localappdata & "\Programs\Python")
If pythonwPath = "" Then pythonwPath = FindOnPath()
If pythonwPath = "" Then pythonwPath = FindInPythonRoot(WshShell.ExpandEnvironmentStrings("%ProgramFiles%"))

If pythonwPath = "" Then
    MsgBox U("\u627E\u4E0D\u5230\u53EF\u7528\u7684 Python\uFF0C\u7121\u6CD5\u555F\u52D5 Syntra\u3002\n\n\u8ACB\u5148\u96D9\u64CA\u300C\u4E00\u9375\u5B89\u88DD_Syntra.bat\u300D\u5B8C\u6210\u5B89\u88DD\uFF0C\u518D\u91CD\u65B0\u958B\u555F\u3002"), vbExclamation, "Syntra"
    WScript.Quit 1
End If

' 0 = hide the console window completely.
On Error Resume Next
WshShell.Run """" & pythonwPath & """ """ & appScript & """", 0, False
If Err.Number <> 0 Then
    MsgBox U("\u555F\u52D5 Syntra \u5931\u6557\uFF1A") & vbCrLf & pythonwPath & vbCrLf & Err.Description, vbExclamation, "Syntra"
    WScript.Quit 1
End If
On Error GoTo 0
