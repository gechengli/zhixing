# 外部依赖与权利范围

| 项目 | 来源与许可证线索 | 候选处理 |
| --- | --- | --- |
| CPython 3.13 x64 | [官方 Python 下载](https://www.python.org/downloads/windows/)，适用 [PSF 及随附许可](https://docs.python.org/3/license.html) | 用户从官方安装，无二进制随包 |
| Windows .NET Framework 4.8 | Windows 系统组件，适用 Microsoft 条款 | 系统提供，无二进制随包 |
| 原生桌面版 .NET 8 | [Microsoft 下载](https://dotnet.microsoft.com/download/dotnet/8.0)，[运行库许可](https://github.com/dotnet/runtime/blob/main/LICENSE.TXT) 及随附第三方通知 | 原生构建需官方 SDK 与 Desktop Runtime |
| WebView2 SDK 1.0.4402.50 | [官方 NuGet](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50)，分发范围以包内 LICENSE 和 NOTICE 为准 | 浏览器版无需此包。原生候选附 Core、WinForms 和 x64 Loader 及对应 LICENSE、NOTICE。正式签名前由 SignPath 确认这些第三方组件的包内处理方式 |
| WebView2 Evergreen Runtime | [Microsoft 官方发行选项](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) | 用户单独取得，无固定版、引导程序或浏览器随包 |
| Ollama 0.40.24 | [上游 MIT 许可](https://github.com/ollama/ollama/blob/main/LICENSE)，仓库保留通知 app/licenses/OLLAMA.txt | 可选，使用官方运行器，知行校验兼容版本和文件。无运行器或模型权重随包 |
| Qwen 模型 | app/licenses/3b.txt 为上游研究许可，app/licenses/7b.txt 为 Apache 2.0 | 仅保留调用所需清单和外部许可。许可文本及模型不纳入候选 MIT 授权 |
| MSVC / Windows SDK、JDK、Node.js | 评测可选依赖，适用各自发布许可 | 用户按所用语言从项目官方获取。语义分析库和开发工具不随包 |

公开版经确认可授权的自有代码采用 MIT，并保留版权声明 Copyright (c) 2026 gechengli。原创演示题随包提供，其他贡献、素材、商标及第三方文本的授权仍以各自权利和通知为准。私人题库、个人进度和模型权重排除在候选包之外。审核版使用系统默认图标。
