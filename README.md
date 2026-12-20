# 知行 4.7

知行是个人编程练习和复习用的 Windows 桌面程序。支持选择、填空、自编程题库、C/C++、Python、Java 和 JavaScript 的本地运行与评测。编程轮次限时，答案与评测结果仅供练习。模拟考试按本机计时与评分，知行不代表学校提供正式监考或成绩认证。

此源码副本附原创的灯具清点演示题，包含一道编程题、一道选择题、一道填空题和六道关联变式。保留模拟考试界面与引擎，试卷列表为空。使用自己有权使用的题库内容。题库中的自编程题 JSON 以 U 加数字作为 ID，io 和 fixed 分别保存样例和固定测试的输入输出对，pool 和 draw 可用于追加抽测。选项和填空的文件格式可参考相应演示文件。

## 在 Windows x64 从源码启动

1. 从 Microsoft 安装 .NET SDK 8.0.419 和 WebView2 Evergreen Runtime。从 Python 官方下载 Windows x64 的 CPython 3.12 嵌入式 ZIP，解压到从源码构建生成的 `publish\runtime` 中。运行前确认其中存在 `python.exe` 与同版本标准库。无需全局修改 PATH。
2. 在源码根目录执行 `dotnet publish desktop/Zhixing.csproj -c Release -r win-x64 --self-contained true -o publish`。工程固定 WebView2 SDK 1.0.4402.50，由 NuGet 恢复。
3. 从源码根目录把 `app` 与 `题库` 目录复制到 `publish` 下。确认 `publish\知行.exe`、`publish\runtime\python.exe`、`publish\app\gui.py` 与 `publish\题库\自编题.json` 就位。
4. 双击 `publish\知行.exe`，在独立窗口完成首次设置。默认无边框全屏，F11 往返，也可以用右上角的退出全屏按钮。Alt+F4 走正常退出流程。
5. 根据所选语言自行提供编译或解释工具。C/C++ 使用本机 Visual Studio C++ 工具或兼容编译器，Java 需要 JDK，JavaScript 需要 Node.js，Python 使用上面提供的 CPython。语义补全还依赖对应分析组件。公开源码未随附 Jedi、Parso、TypeScript、Java 分析器及预编译原生启动守门程序。可直接使用轻量编辑功能，Windows 评测回退到带进程约束的 Python 守门程序。评测进程约束不构成完整隔离，只运行可信代码。

首次运行建议新建独立目录，避免覆盖私用版及其题库。卸载前先正常退出，备份 `workspace` 和自编题库，再删除自己创建的程序目录与快捷方式。若需移除 WebView2 本应用缓存，目录为 `%LOCALAPPDATA%\Zhixing\DesktopWebView2`，同一用户下的其他知行副本可能共用该目录。

## 数据与联网

练习记录、草稿、分数和设置写入本机程序目录下的 `workspace`。AI 与自动检查更新默认关闭。发行源在源码中未配置。使用联网复盘时需自行选定服务商和模型，并在发送前确认接收方与内容。服务商可按其规则处理请求及收费。API 密钥保留在当前应用会话中。连接测试不发送题目、答案或代码。避免在题目和代码中写入秘密。

本地 AI 模式使用单独取得的官方 Ollama 运行器及对应模型，授权和空间要求随模型选择提示。本仓库只包含模型元数据与许可文本，不包含模型权重或工具链。源码副本没有附带已打包的 Windows 安装程序。

## 许可

项目源码公开供查看。仓库未声明授予项目的通用开源许可证。Windows 运行库、WebView2、Ollama、模型和其他工具由各自权利人按其许可提供。相关模型与 Ollama 许可文本见 `app/licenses`。
