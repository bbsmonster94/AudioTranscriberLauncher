Option Explicit
Dim fso, shell, base, pyw, script, ps, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = base & "\.runtime\Python311\pythonw.exe"
script = base & "\main.pyw"
If fso.FileExists(pyw) Then
  shell.CurrentDirectory = base
  shell.Run Chr(34) & pyw & Chr(34) & " " & Chr(34) & script & Chr(34) & " --auto-setup", 0, False
  WScript.Quit
End If
' Try the Python 3.11 Windows launcher without showing a console.
ps = "$ErrorActionPreference='Stop'; $base='" & Replace(base, "'", "''") & "'; " & _
     "$py=Get-Command pyw.exe -ErrorAction SilentlyContinue; " & _
     "if($py){Start-Process -FilePath $py.Source -ArgumentList @('-3.11','" & Replace(script, "'", "''") & "','--auto-setup') -WorkingDirectory $base; exit 0}; " & _
     "$dir=Join-Path $base '.runtime\Python311'; New-Item -ItemType Directory -Force -Path $dir | Out-Null; " & _
     "$installer=Join-Path $env:TEMP 'python-3.11.9-amd64.exe'; " & _
     "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; " & _
     "(New-Object Net.WebClient).DownloadFile('https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe',$installer); " & _
     "$sig=Get-AuthenticodeSignature $installer; if($sig.Status -ne 'Valid'){throw 'Invalid Python installer signature'}; " & _
     "Start-Process -FilePath $installer -ArgumentList @('/quiet','InstallAllUsers=0',('TargetDir='+$dir),'Include_launcher=0','Include_pip=1','Include_tcltk=1','Include_test=0','Shortcuts=0','PrependPath=0') -Wait; " & _
     "$pythonw=Join-Path $dir 'pythonw.exe'; if(!(Test-Path $pythonw)){throw 'Python install failed'}; " & _
     "Start-Process -FilePath $pythonw -ArgumentList @('" & Replace(script, "'", "''") & "','--auto-setup') -WorkingDirectory $base"
shell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command " & Chr(34) & ps & Chr(34), 0, False
