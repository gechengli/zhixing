# 知行 4.7.1 Windows 审核版

需要 Windows x64、系统 .NET Framework 4.8、浏览器及单独安装的官方 CPython 3.13 x64。解压完整 ZIP 后，用 PowerShell 运行 `py -3.13-64 manage.py install "D:\Zhixing Open"`，目标必须是新目录。进入目录双击「知行.exe」，浏览器打开后从页面正常退出知行。如 Python Launcher 不在 Windows 目录，可在当前 PowerShell 设置 `$env:ZHIXING_PYTHON` 为官方 Python 的绝对路径，并从同一窗口运行「知行.exe」。

退出后在原解压目录运行 `py -3.13-64 manage.py uninstall "D:\Zhixing Open"`。卸载会保留题库、设置、进度、模型及其它用户文件。程序不写注册表，不自动安装依赖。公开候选尚未签名，应用内更新发行源未启用。
