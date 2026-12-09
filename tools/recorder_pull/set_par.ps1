# Saves the read-only URL (PAR) of the kalshi-rec bucket for pull.ps1. Run it yourself, Joan, in PowerShell:
#   powershell -ExecutionPolicy Bypass -File tools\recorder_pull\set_par.ps1
# The URL is asked with a hidden prompt and saved encrypted with Windows DPAPI for your user only
# (%LOCALAPPDATA%\kalrec\par.dat). It is never shown and never goes into any project file.
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'kalrec'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$sec = Read-Host -AsSecureString 'Paste the bucket URL (PAR) and press Enter'
$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
if (-not ($plain -match '^https://[a-z0-9.-]+\.(oraclecloud\.com|oci\.customer-oci\.com)/p/\S+/b/kalshi-rec/o/?$')) {
    $plain = $null
    Write-Host 'That does not look like a kalshi-rec bucket PAR (https://objectstorage...oraclecloud.com/p/.../b/kalshi-rec/o/). Nothing saved.'
    exit 1
}
$plain = $null
ConvertFrom-SecureString $sec | Set-Content -Encoding ascii -Path (Join-Path $dir 'par.dat')
Write-Host "OK: saved encrypted for $env:USERNAME in $dir\par.dat. Renew it before it expires (about 80 days)."
