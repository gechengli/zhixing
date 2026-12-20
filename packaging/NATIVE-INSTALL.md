# 知行 4.7.1 原生 Windows 审核候选

安装前请备妥 Microsoft 官方 .NET 8 Desktop Runtime x64 和 WebView2 Evergreen Runtime，以及官方 CPython 3.13 x64。依赖均需单独取得，包内附 WebView2 SDK 组件和相应许可通知。

解压后运行 `py -3.13-64 manage.py install "D:\Zhixing Native Review"`，选择尚不存在的目录。将官方 Python 嵌入版放入安装目录的 runtime，或在启动知行的 PowerShell 进程设置 `$env:ZHIXING_PYTHON` 指向官方 Python 的完整路径。运行所装「知行.exe」。

从窗口正常退出后，回到解压目录运行 `py -3.13-64 manage.py uninstall "D:\Zhixing Native Review"`。程序文件被移除，练习数据与用户提供的依赖保留。要撤回本次隔离安装，卸载后可重新打开原安装。在正式签名与引导准备完成前，应用内更新保持禁用。
