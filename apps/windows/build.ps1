param([switch]$Smoke)
$ErrorActionPreference='Stop'
Set-Location (Join-Path $PSScriptRoot '../..')
$cache='data\vrs_cache\native-tools'
$wv="$cache/webview"
$wix="$cache/wix"
$bin='data\vrs_cache\win64'
New-Item -ItemType Directory -Force -Path $bin,'dist' | Out-Null
Copy-Item -Path "$wv\lib\net462\*.dll","$wv\build\native\x64\WebView2Loader.dll","$wv/LICENSE.txt" -Destination $bin
$compiler="$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$options=@('/nologo','/platform:x64','/win32manifest:apps\windows\app.manifest','/codepage:65001','/win32icon:apps\windows\app.ico',"/r:$bin\Microsoft.Web.WebView2.Core.dll","/r:$bin\Microsoft.Web.WebView2.WinForms.dll")
if ($Smoke) {
  & $compiler @options /define:SMOKE /target:exe "/out:$bin\Smoke.exe" apps\windows\AeroPattern.cs
  if ($LASTEXITCODE) {throw 'Smoke compilation failed'}
  Copy-Item apps\windows\AeroPattern.exe.config "$bin\Smoke.exe.config"
  & "$bin\Smoke.exe"
  exit $LASTEXITCODE
}
& $compiler @options /target:winexe "/out:$bin\AeroPattern.exe" apps\windows\AeroPattern.cs
if ($LASTEXITCODE) {throw 'Compilation failed'}
Copy-Item apps\windows\AeroPattern.exe.config "$bin\AeroPattern.exe.config"
& "$wix/candle.exe" -nologo -arch x64 "-dBin=$bin" -out "$bin/setup.wixobj" apps\windows\setup.wxs
if ($LASTEXITCODE) {throw 'WiX compile failed'}
& "$wix/light.exe" -nologo -spdb -sval -out dist/AeroPattern-1.0.1-Windows-x64.msi "$bin/setup.wixobj"
if ($LASTEXITCODE) {throw 'WiX link failed'}
Get-FileHash dist/AeroPattern-1.0.1-Windows-x64.msi
