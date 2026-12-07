Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "C:\NSSilverLayer\scripts"
sh.Run "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""C:\NSSilverLayer\scripts\VET_NS_Silver_Years.ps1""", 0, True
