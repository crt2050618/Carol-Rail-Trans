@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 请在 GitHub 仅选 Only select repositories 下的 Carol-Rail-Trans。
echo 确认 Actions 权限为 Read and write，其他权限保留默认，设置有效期。
echo 生成令牌后粘贴到下方 Wrangler 隐藏输入框，按回车。不要发到聊天中。
start "" "https://github.com/settings/personal-access-tokens/new?name=AeroPattern-Radar&target_name=crt2050618&actions=write"
call npx.cmd --yes wrangler secret put GITHUB_DISPATCH_TOKEN --name aeropattern-radar
if errorlevel 1 (
  echo 未完成授权。请检查是否已登录 Cloudflare。
) else (
  echo 已保存到雷达 Worker。下次云端检查生效，不需要保持电脑开机。
)
pause
