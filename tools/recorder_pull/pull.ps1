# Hourly pull of the kalrec recorder data (task KalshiResearch-RecorderPull). Decrypts the PAR saved by
# set_par.ps1 (DPAPI, this user only) and gives it to pull.py in an environment variable of that process only.
#   powershell -ExecutionPolicy Bypass -File tools\recorder_pull\pull.ps1 [-Python <python.exe>] [-Dest <folder>]
param([string]$Python = 'python', [string]$Dest = 'D:\Research\kalshi\data\raw\oracle_rec')
$ErrorActionPreference = 'Stop'
$file = Join-Path $env:LOCALAPPDATA 'kalrec\par.dat'
if (-not (Test-Path $file)) { Write-Host 'No PAR saved: Joan runs set_par.ps1 once.'; exit 4 }
$sec = Get-Content -Path $file | ConvertTo-SecureString
$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $env:KALREC_PAR = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
try {
    & $Python -I (Join-Path $PSScriptRoot 'pull.py') --dest $Dest
    $code = $LASTEXITCODE
} finally { Remove-Item Env:\KALREC_PAR -ErrorAction SilentlyContinue }
exit $code
