# Tạo shortcut FDown trên Desktop (có logo)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'FDown.lnk'))
if ($pyw) { $lnk.TargetPath = $pyw; $lnk.Arguments = '"' + (Join-Path $dir 'app.py') + '"' }
else { $lnk.TargetPath = Join-Path $dir 'FDown.bat' }
$lnk.WorkingDirectory = $dir
$lnk.IconLocation = (Join-Path $dir 'logo.ico')
$lnk.Description = 'FDown - Tải video Facebook hàng loạt'
$lnk.Save()
Write-Host 'Da tao shortcut FDown tren Desktop'
