# AeroPattern 1.0.0

[官网与安装包](https://aeropattern.pages.dev/) · [统一在线应用](https://crt2050618.github.io/Carol-Rail-Trans/)

Android 和 Windows 客户端分别用 Android System WebView 和 Microsoft Edge WebView2 显示同一个 HTTPS 页面。安装包只含启动程序、运行时接口和图标，首次打开需要联网。Windows 在当前用户的开始菜单创建快捷方式，使用单独的浏览器配置目录。安装包没有 Authenticode 证书，系统可能显示未知发布者。无法核实来源时可直接用网页版。

## 维护边界

- 公开查询、收藏、彩绘、航线和账户共用 `pages_src/`。保留原应用地址和原浏览器存储键。安装包、浏览器和原本机站点各有自己的收藏和历史。应用不访问本地 SQLite、后台任务或密钥文件。本地管理版仍在 http://127.0.0.1:8000 提供采集、导入及数据库管理。
- 改查询界面时编辑 `pages_src/index.html`、`css/mobile.css`、`js/pages_app.js`。两种网页共用的航空组件在 `frontend/js/flight-view.js`、`frontend/js/library.js` 和对应 CSS。官网在 `pages_src/download`。颜色使用深浅主题变量。保留元素 ID 和快照格式的兼容性，通常无需重发安装包。
- `build_pages.py` 从原始快照只读构建。客户端在前台每分钟检查发布时间。当页面恢复可见、网络重连时也检查。自动采集约每十分钟一轮，存在排队和发布延时。缓存只供本设备查看上次成功的公开数据。浏览器收回存储空间后可能需要重新联网。Service Worker 不缓存账户、私钥、代理请求和第三方图片。
- 原生版本当前只允许统一应用地址在窗口中运行。更改网站主机或目录前要先更新两个客户端。未来增添系统能力请分别修改原生目录，避免向任意网页开放本地接口。

## 在 Windows 11 x64 重建

在仓库根目录使用 PowerShell 7。需有 .NET Framework 4.x 编译器。可用下列脚本校验并解压指定版本的官方工具到忽略目录，构建普通网页无需这些工具。

```powershell
.\.venv\Scripts\python.exe apps/tools.py
pwsh.exe -NoProfile -File apps/windows/build.ps1
pwsh.exe -NoProfile -File apps/windows/build.ps1 -Smoke
pwsh.exe -NoProfile -File apps/android/build.ps1
```

**保管原安卓签名。** 当前发行身份保存在忽略目录 `data/signing`。口令受当前 Windows 用户 DPAPI 保护，复制目录本身不保证能换机恢复。在换机或重装前，用原账户备份可移植的加密密钥库，单独安全保存口令。不要提交、上传或共享这些文件。仅创建全新应用时使用 `-CreateKey`。不能用新密钥覆盖安装旧版本。

## 发布检查

1. 更新 Android 清单版本和 versionCode、Windows 程序和 MSI 版本、下载链接、文件名及 `prepare_site.py` 中的版本。保留包名、签名和 MSI UpgradeCode。核对 `dist` 下对应的两个安装包，用 Get-FileHash 更新 `pages_src/download/SHA256SUMS.txt`。不要替换已发布版本。
2. 运行 pytest、Node 测试及 stdlib 静态构建。分别检查两种视口、无网络重开和联网恢复。推送代码后先核对 GitHub Pages，再将这两个文件和校验清单发布到对应 GitHub Release。
3. 运行 `.\.venv\Scripts\python.exe apps/prepare_site.py`，它核对摘要，只复制指定的七个公开文件和响应头。使用 `npx.cmd wrangler pages deploy <输出目录> --project-name aeropattern --branch preview` 预览。核对直链下载摘要、官网日历和跳转，确认后发布相同目录到 main。仅修改官网时无需重新构建应用。回滚使用上一版 Pages 部署，勿回滚历史航班快照。
