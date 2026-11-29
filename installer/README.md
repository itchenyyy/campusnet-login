# 构建安装版

安装版 = PyInstaller 独立程序 + Inno Setup 安装器。

## 1. 构建独立程序

在项目根目录执行（路径按实际项目目录调整）：

```bat
python -m PyInstaller --noconfirm --clean --windowed ^
  --name CampusNetLogin ^
  --icon "%CD%\assets\icon.ico" ^
  --add-data "%CD%\assets;assets" ^
  --collect-all playwright ^
  --hidden-import playwright.sync_api ^
  --distpath dist ^
  --workpath build\pyinstaller ^
  --specpath build ^
  app.py
```

产物为 `dist\CampusNetLogin\CampusNetLogin.exe`。

## 2. 编译安装器

安装 [Inno Setup 6](https://jrsoftware.org/isinfo.php)，然后：

```bat
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\installer.iss
```

或使用当前用户安装路径：

```bat
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" installer\installer.iss
```

产物在 `dist\installer\校园网一键认证-安装程序-v0.1.0.exe`。

## 说明

- `installer.iss` 使用相对路径引用 `dist\CampusNetLogin` 和 `README.md`。
- 安装器默认安装到 `%LOCALAPPDATA%\Programs\CampusNetLogin`，不需要管理员权限。
- `CreateUninstallRegKey=no`：部分受限 Windows 账户拒绝写卸载注册表项；开始菜单卸载快捷方式仍然保留。
- 安装包未签名，公开分发时建议在 Release 中说明 SmartScreen 提示。
