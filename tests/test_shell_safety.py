"""Read-only terminal commands run at once; anything that could change something, or leak, must ask."""
import pytest

from tools.shell_safety import is_read_only, is_secret_path

LOOKS = [
    "dir", "ls", "Get-ChildItem", 'Get-ChildItem "C:\\Users\\me\\My Files" -Recurse -File',
    "Get-ChildItem $env:USERPROFILE\\Downloads | Sort-Object Length -Descending | Select-Object -First 5",
    "gci ~/Downloads | Where-Object { $_.Length -gt 100MB } | select Name, Length",
    "Get-ChildItem | Select-Object Name, @{n='MB';e={[math]::Round($_.Length/1MB,2)}}",
    "Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 10 Name, @{Name='MB';Expression={$_.WorkingSet64/1MB}}",
    "(Get-ChildItem C:\\x -File).Count", "(Get-ChildItem C:\\x -Recurse -File | Measure-Object Length -Sum).Sum / 1GB" , "Get-Date", "whoami",
    "Get-NetTCPConnection -LocalPort 8000", "ipconfig", "ipconfig /all", "netstat -ano", "Get-PSDrive C",
    "git status", "git log --oneline -5", "git diff HEAD~1", "git branch", "git branch -a", "git remote -v", "git stash list",
    "node --version", "npm ls --depth 0", "pip list", "winget search vlc", "winget list", "Get-Content C:\\x\\notes.txt",
    "Get-ChildItem; Get-Date", "Get-Service | Where-Object {$_.Status -eq 'Running'}", "ping google.com",
]

CHANGES = [
    "", "echo hi", "Remove-Item x.txt", "del x.txt", "rm -r x", "rd /s x", "mkdir x", "New-Item x", "Move-Item a b", "Copy-Item a b",
    "Set-Content a b", "Get-Date > x.txt", "Get-Date >> x.txt", "Get-Process | Out-File x", "Get-Process | Stop-Process",
    "Get-ChildItem | Remove-Item", "Get-ChildItem | ForEach-Object { Remove-Item $_ }", "Get-ChildItem | % Delete",
    "Get-ChildItem | ForEach-Object Delete", "Get-ChildItem | Where-Object { Remove-Item $_ }",
    "Get-ChildItem | Where-Object { $_.Delete() }", "(Get-Item x).Delete()", "(Get-Process notepad).Kill()",
    "Get-ChildItem | Select-Object @{n='x';e={Remove-Item $_}}", "Get-ChildItem | Select-Object @{n='x';e={$_.Delete()}}",
    "Get-Date; Remove-Item x", "Get-Date && del x", "Get-Date || del x", "Get-Date & del x", "& 'evil.exe'", "Get-Date `\n del x", "Get-Date\ndel x",
    "Get-ChildItem $(Remove-Item x)", "Get-ChildItem (Remove-Item x)", "Get-ChildItem @(del x)", '"$(del x)"', "[IO.File]::Delete('x')",
    "$x = 1", "$env:PATH", "Get-ChildItem env:", "gci env:GROQ_API_KEY", "Invoke-WebRequest http://x", "iwr x", "iex 'x'", "curl http://x",
    "Start-Process notepad", "shutdown /s", "npm install", "npm run build", "npm test", "pip install x", "python x.py", "python -c 'x'", "node x.js",
    "winget install vlc", "winget upgrade --all", "git push", "git commit -m x", "git checkout .", "git reset --hard", "git clean -fd",
    "git branch -D main", "git branch new", "git remote add x y", "git stash", "git stash drop", "git tag v1", "git diff --output=x", "git -c core.pager=x log",
    "git log --ext-diff", "git config --global x y", "netsh wlan show profile home key=clear", "ipconfig /release", "Get-Content *.txt",
    "Get-ChildItem | Get-Content", "Get-ChildItem \\\\evil\\share", "dir '\\\\evil\\share'", "Get-ChildItem -OutVariable x", "Get-CimInstance x -ComputerName y",
    "Get-Content .env", "type C:\\p\\.env.local", "cat ~/.ssh/id_rsa", "Get-Content 'C:\\p\\credentials.json'", "gc C:\\p\\token.json", "git show HEAD:.env",
    "git diff .env", "Get-Content server.pem", "Get-Content C:\\Users\\me\\.aws\\credentials", "select x", "sort x", "Get-Process -Name $x", "reg query HKLM",
    "Get-ItemProperty HKCU:\\x", "Get-Clipboard", "Get-ChildItem cert:", "docker rm x", "gh pr merge 1", "gh repo delete x", "Get-Process |", "| Get-Process",
    "Get-ChildItem | Sort-Object { del x }", "Get-ChildItem | Sort-Object {del}", "Get-Help x; calc", "calc", "notepad", "Get-ChildItem --% & del x", "ls -pv y",
]


@pytest.mark.parametrize("cmd", LOOKS)
def test_looking_does_not_need_permission(cmd):
    assert is_read_only(cmd)


@pytest.mark.parametrize("cmd", CHANGES)
def test_anything_else_does(cmd):
    assert not is_read_only(cmd)


@pytest.mark.parametrize("path,secret", [
    ("C:\\p\\.env", True), ("C:\\p\\.env.production", True), ("C:/p/token.json", True), ("C:\\Users\\me\\.ssh\\config", True),
    ("C:\\p\\server.key.pem", True), ("C:\\p\\environment.md", False), ("C:\\p\\tokens_design.md", False), ("C:\\p\\cookies.tsx", False),
    ("C:\\p\\notes.txt", False)])
def test_secret_files_are_recognised(path, secret):
    assert is_secret_path(path) is secret
