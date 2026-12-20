# Windows 构建与验收

候选源基于公开提交 208b9f2a78499f5fdd16b70b313c7a13f0b56a15，并合并已验收的自有沙箱和计时源码。审核版本为 4.7.1。

浏览器版从源码根目录运行 `py -3.13 -B packaging/package.py`。使用系统 .NET Framework C# 编译器。安装方法见 packaging/INSTALL.md。

原生版使用 Windows Forms 和 WebView2。从源码根目录运行 `./packaging/native.ps1 -Dotnet <官方dotnet.exe完整路径> -Python <官方python.exe完整路径>`。本地验收使用 ZIP 版 .NET SDK 8.0.428，按微软发布元数据核对 SHA-512。脚本也可通过 `-NuGetSource` 指定只含核对过的官方 WebView2 1.0.4402.50 的离线源。构建环境变量仅在当前进程生效。结果位于同级 out。

原生 ZIP 包含项目编译产物、使用所需的三个 WebView2 SDK DLL、随附许可与通知、公开演示题及安装卸载入口。WebView2 Evergreen、.NET Desktop Runtime 8、Python 和其他工具链由用户单独获取。安装与卸载见 packaging/NATIVE-INSTALL.md。

工作流生成本地可复核的未签名审核产物。项目上线前补齐正式公开构建链接与哈希记录。现有安装需要独立的一次性签名引导，见签名政策。
