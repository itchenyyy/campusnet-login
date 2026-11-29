# Contributing

感谢你愿意改进这个项目。

## 开发环境

- Windows 10/11
- Python 3.10+
- Microsoft Edge（推荐）
- 安装依赖：

  ```bat
  python -m pip install -r requirements.txt
  ```

## 提交前检查

```bat
python -m compileall -q app.py campusnet tools tests
python -m unittest discover -s tests -v
```

如果修改了浏览器填表逻辑，建议再跑一次本地模拟认证页：

```bat
python tests\browser_smoke.py
```

需要真实 Edge；在受限沙箱中可能无法启动浏览器。

## 代码约定

- 保持 Windows 原生依赖，不引入需要管理员权限的组件。
- 不把密码、DPAPI token、真实账号、校园门户 token 写入日志或测试。
- 新增学校适配优先通过“高级 → 自定义选择器”或通用定位逻辑实现，避免写死某校 URL。
- 修改 UI 后运行 `python tools\ui_smoke.py` 检查 125% DPI 下的截图。
- 安装器脚本在 `installer/installer.iss`，构建说明见 `installer/README.md`。

## Pull Request

1. Fork 并新建分支。
2. 提交小而清晰的改动。
3. 在 PR 描述中说明测试方式；如果涉及某校门户，请先打码。
4. 不要提交 `data/`、`dist/`、`build/`、日志、安装包或本地配置。

## Issue

- Bug 模板会要求系统版本、Python/Edge 版本、复现步骤和脱敏日志。
- 不要在公开 Issue 中贴真实密码、学号、宿舍 IP 或未打码截图。
