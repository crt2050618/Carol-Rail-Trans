# ☁️ GitHub 0 元 24 小时云端自动抓拍配置指南

即使你电脑关机，GitHub Actions 免费云端机器也会每 **2 小时**自动运行一次 `cloud_collect.py`，把中国及亚太热门枢纽的真实在飞航班保存到 `cloud_data/flights/YYYY-MM-DD.json`（自动滚动清理 **30 天以外**的旧文件，永远轻巧不膨胀，且绝不包含任何 API Key）。

## 只需 3 步开启（全程免费 0 元）

### 第 1 步：在 GitHub 建一个空仓库
1. 打开 https://github.com/new （如未注册，先免费注册一个 GitHub 账号）。
2. `Repository name` 随便填一个英文名，例如：`aeropattern-radar`。
3. 可见性选 **Private（私有仓库）** 或 **Public（公开仓库）** 都可以：
   - 私有仓库每月免费 2,000 分钟（本项目每月只用约 240 分钟，绰绰有余）；
   - 公开仓库免费额度无限制。
4. **不要勾选** README / .gitignore / License（保持空仓库），点击 **Create repository**。
5. 复制页面上的仓库地址（例如 `https://github.com/你的用户名/aeropattern-radar.git`）。

### 第 2 步：把本地项目推上去（让 AI 帮你执行，或自己运行 2 条命令）
把复制好的仓库地址直接发给对话里的 AI，或者在项目目录打开命令行运行：
```powershell
git remote add origin https://github.com/你的用户名/aeropattern-radar.git
git push -u origin main
```
（首次推送时 Windows 会弹出 GitHub 网页登录窗口，点一下「Sign in with your browser」授权即可。）

### 第 3 步：确认云端自动任务已启动
1. 刷新你的 GitHub 仓库页面，点击顶部 **Actions** 标签页；
2. 点击左侧 **AeroPattern 24/7 Cloud Radar Collector**；
3. 点右上角 **Run workflow** 手动试跑一次，看到绿色对勾 ✅ 即表示云端 24 小时抓拍已正式上线！

---

## 日常怎么把云端攒好的数据同步回自己电脑？
打开软件网页 http://127.0.0.1:8000 ，直接点击右上角 **「☁️ 同步云端数据」** 按钮（或双击项目文件夹里的 `sync_cloud.bat`），1 秒钟就能把云端近 30 天攒下的真实航班全部合并进你的本地数据库！
