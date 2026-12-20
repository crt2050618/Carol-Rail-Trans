# ☁️ AeroPattern 0 元云端账号服务部署指南（Cloudflare Workers + D1）

部署完成后，你的**电脑本地版**和**手机在线版**将共用同一个账号系统：
- 用户名任意填写、全站唯一不重复；
- 密码严格校验 **8–15 位，且至少包含 1 个字母和 1 个数字**（PBKDF2 加盐哈希存库）；
- 登录后填入的 DeepSeek / 千问 / Gemini API Key 使用 **AES-256-GCM 加密**存在你的专属 Cloudflare D1 数据库中，**手机和电脑登录同一账号自动共享**，且通过云端代理转发彻底解决手机端跨域问题！

## 3 分钟 0 元部署步骤（永久免费，每天 10 万次请求，不休眠）

1. 先前往 https://dash.cloudflare.com/sign-up 免费注册一个 Cloudflare 账号（无需绑卡）。
2. 在项目文件夹中双击 `cloud_auth_worker\deploy_worker.bat`，按提示完成：
   - 浏览器授权登录 Cloudflare (`wrangler login`)；
   - 自动创建 D1 数据库 `aeropattern-auth-db` 并初始化表结构；
   - 自动生成随机高强度 `JWT_SECRET` 和 `VAULT_SECRET` 加密密钥存入 Cloudflare Secrets（绝不写入 Git）；
   - 自动部署 Worker，并在完成后自动将你的 `https://aeropattern-auth.xxx.workers.dev` 地址写入 `cloud_data/auth_config.json`！
3. 把更新后的 `cloud_data/auth_config.json` 推送到 GitHub（或告诉我一声由我帮你推），30 秒后手机在线版与电脑本地版就全部正式启用跨端云账号共享了！
