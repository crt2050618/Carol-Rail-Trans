@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   AeroPattern 0-Cost Cloudflare Workers + D1 Auth Deployer
echo ============================================================
echo.

echo [1/5] Logging in to Cloudflare in your browser...
call npx wrangler login
if errorlevel 1 (
    echo [ERROR] Cloudflare login failed.
    pause
    exit /b 1
)

echo.
echo [2/5] Creating D1 database "aeropattern-auth-db" (if not exists)...
echo       NOTE: Copy the database_id shown below into wrangler.toml if first time!
call npx wrangler d1 create aeropattern-auth-db
echo.
echo Please check wrangler.toml has your real database_id, then press any key to init schema and deploy...
pause

echo.
echo [3/5] Initializing D1 tables (users + user_vault)...
call npx wrangler d1 execute aeropattern-auth-db --remote --file=./schema.sql

echo.
echo [4/5] Setting encrypted JWT_SECRET and VAULT_SECRET (random 32-byte keys)...
powershell -NoProfile -Command "$s = -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | ForEach-Object {[char]$_}); $s | npx wrangler secret put JWT_SECRET"
powershell -NoProfile -Command "$s = -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | ForEach-Object {[char]$_}); $s | npx wrangler secret put VAULT_SECRET"

echo.
echo [5/5] Deploying Cloudflare Worker...
call npx wrangler deploy
echo.
echo [DONE] Copy the https://aeropattern-auth.xxx.workers.dev URL above into cloud_data\auth_config.json !
pause
