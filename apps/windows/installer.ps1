$ErrorActionPreference='Stop'
Set-Location (Join-Path $PSScriptRoot '../..')
$msi='dist/AeroPattern-1.0.1-Windows-x64.msi'
$exe='dist/AeroPattern-1.0.1-Windows-x64-Setup.exe'
$hash=(Get-FileHash $msi -Algorithm SHA256).Hash
$digest='data/vrs_cache/win64/digest.txt'
New-Item -ItemType Directory -Force 'data/vrs_cache/win64' | Out-Null
Set-Content -LiteralPath $digest -Value $hash -Encoding ascii
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /platform:x64 /codepage:65001 /target:winexe /win32manifest:apps\windows\installer.manifest /r:Microsoft.CSharp.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /win32icon:apps\windows\app.ico "/out:$exe" "/resource:$msi,package.msi" "/resource:$digest,digest.txt" apps\windows\Installer.cs apps\windows\Wizard.cs
if ($LASTEXITCODE) { throw 'Setup compilation failed' }
$check=Start-Process -FilePath $exe -ArgumentList '/verify' -WindowStyle Hidden -Wait -PassThru
if ($check.ExitCode) { throw 'Embedded MSI verification failed' }
Get-FileHash $exe -Algorithm SHA256 | Format-List
