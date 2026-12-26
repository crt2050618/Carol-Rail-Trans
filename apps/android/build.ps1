# Run from repository root on Windows. Keep the release identity across upgrades.
param([switch]$CreateKey)
$ErrorActionPreference='Stop'
Set-Location (Join-Path $PSScriptRoot '../..')
$cache='data/vrs_cache/native-tools'
$java=(Get-ChildItem "$cache/java/*/bin/java.exe" | Select-Object -First 1).DirectoryName
$sdk="$cache/sdk-build-tools/android-16"
$platform="$cache/sdk-platforms/android-36/android.jar"
$out='dist/AeroPattern-1.0.0-Android.apk'
$build="data/vrs_cache/apk-$([guid]::NewGuid().ToString('N'))"
$identity='data/signing'
$store="$identity/aeropattern.p12"
$secret="$identity/release.dpapi"
function Invoke-AndroidTool($tool) {
  & $tool @args
  if ($LASTEXITCODE -ne 0) { throw "Build failed at $tool" }
}
foreach ($dir in @('dist',"$build/res/drawable-nodpi","$build/classes","$build/dex")) {
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
}
Copy-Item -LiteralPath 'pages_src/icon-192.png' -Destination "$build/res/drawable-nodpi/icon.png"
Invoke-AndroidTool "$sdk/aapt2.exe" compile --dir "$build/res" -o "$build/resources.zip"
Invoke-AndroidTool "$sdk/aapt2.exe" link -I $platform --manifest apps/android/AndroidManifest.xml -o "$build/base.apk" "$build/resources.zip"
Invoke-AndroidTool "$java/javac.exe" -encoding UTF-8 --release 8 '-Xlint:-options' -classpath $platform -d "$build/classes" apps/android/MainActivity.java
Invoke-AndroidTool "$java/jar.exe" cf "$build/program.jar" -C "$build/classes" .
Invoke-AndroidTool "$java/java.exe" -cp "$sdk/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 26 --lib $platform --output "$build/dex" "$build/program.jar"
Invoke-AndroidTool "$java/jar.exe" uf "$build/base.apk" -C "$build/dex" classes.dex
Invoke-AndroidTool "$sdk/zipalign.exe" -f 4 "$build/base.apk" "$build/aligned.apk"
try {
  if ($CreateKey) {
    if ((Test-Path $store) -or (Test-Path $secret)) { throw 'Existing release identity must not be replaced.' }
    New-Item -ItemType Directory -Force -Path $identity | Out-Null
    $bytes=New-Object byte[] 36
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $env:AP_SIGNING_PASSWORD=[Convert]::ToBase64String($bytes)
    ConvertTo-SecureString $env:AP_SIGNING_PASSWORD -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -Encoding ascii $secret
    Invoke-AndroidTool "$java/keytool.exe" -genkeypair -alias aeropattern -keystore $store -storetype PKCS12 '-storepass:env' AP_SIGNING_PASSWORD -keyalg RSA -keysize 3072 -validity 11000 -dname 'CN=AeroPattern'
  } else {
    if (!(Test-Path $secret) -or !(Test-Path $store)) { throw 'Restore your signing key. Use -CreateKey only on the first build.' }
    $secured=Get-Content $secret | ConvertTo-SecureString
    $env:AP_SIGNING_PASSWORD=[System.Net.NetworkCredential]::new('', $secured).Password
  }
  Invoke-AndroidTool "$java/java.exe" -jar "$sdk/lib/apksigner.jar" sign --ks $store --ks-key-alias aeropattern --ks-pass env:AP_SIGNING_PASSWORD --v4-signing-enabled false --out $out "$build/aligned.apk"
} finally { Remove-Item Env:AP_SIGNING_PASSWORD -ErrorAction SilentlyContinue }
Invoke-AndroidTool "$java/java.exe" -jar "$sdk/lib/apksigner.jar" verify --verbose $out
Invoke-AndroidTool "$sdk/zipalign.exe" -c 4 $out
Invoke-AndroidTool "$sdk/aapt2.exe" dump badging $out
