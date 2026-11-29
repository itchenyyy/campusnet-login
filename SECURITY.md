# Security Policy

## 支持范围

当前维护 `0.1.x` 版本。

## 报告安全问题

请不要在公开 Issue 中提交以下内容：

- 真实学号、密码、校园网账号
- `config.json`、DPAPI `password_token`
- 带一次性 token 的认证页 URL
- 未打码的失败截图、HTML dump、日志

优先使用 GitHub 仓库的 **Security → Report a vulnerability** 私密报告功能。若仓库未开启该功能，请通过仓库主页公开的联系方式联系维护者，并先只发送最小化、打码后的复现信息。

## 安全设计

- 密码通过 Windows DPAPI（`CryptProtectData`）加密后保存，绑定当前 Windows 用户。
- 日志不打印密码。
- 认证页 URL 在日志中去掉 query，但配置中可能保存完整 URL（部分门户依赖 `ac_id` 等参数）。
- 程序不修改系统网络设置，不破解或绕过校园网认证。
- 安装包未做代码签名，Windows SmartScreen 可能提示未知发布者；请只从本仓库 Releases 下载。

## 已知边界

- 能读取当前 Windows 用户配置目录的恶意程序，仍可能调用 DPAPI 解密密码；这不是本程序能防御的。
- 验证码、短信二次验证、设备绑定必须人工完成。
- 不同学校门户结构差异很大，自动填表失败不视为安全漏洞。
