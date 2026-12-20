using System;
using System.IO;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
[assembly: AssemblyProduct("Zhixing")]
[assembly: AssemblyVersion("4.7.1.0")]
[assembly: AssemblyFileVersion("4.7.1.0")]
[assembly: AssemblyInformationalVersion("4.7.1")]
internal static class Launcher {
    [STAThread]
    private static int Main(string[] args) {
        bool printUrl = args.Length == 1 && args[0] == "--print-url";
        if (args.Length != 0 && !printUrl) return 2;
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Environment.GetEnvironmentVariable("ZHIXING_PYTHON");
        string flags = "";
        if (String.IsNullOrEmpty(python)) {
            python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "py.exe");
            if (!File.Exists(python)) {
                MessageBox.Show("请先安装官方 Python 3.13 x64，或在启动进程中指定 ZHIXING_PYTHON。", "知行");
                return 2;
            }
            flags = "-3.13-64 ";
        }
        try {
            if (!Path.IsPathRooted(python) || !File.Exists(python)) throw new IOException("Python 路径无效。");
            string pythonArgs = flags + "-I -B -X utf8 \"" + Path.Combine(root, "app", "gui.py") + "\" --no-browser";
            var info = new ProcessStartInfo(python, pythonArgs) {
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true
            };
            var workspace = Directory.CreateDirectory(Path.Combine(root,"workspace"));
            using (var guard = new FileStream(Path.Combine(workspace.FullName,".desktop.lock"),
                    FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None))
            using (var process = Process.Start(info)) {
                string line;
                bool opened = false;
                while ((line = process.StandardOutput.ReadLine()) != null) {
                    if (System.Text.RegularExpressions.Regex.IsMatch(line, @"\Ahttp://127\.0\.0\.1:[0-9]{1,5}/#[a-f0-9]{64}\z")) {
                        if (printUrl) Console.WriteLine(line);
                        else Process.Start(new ProcessStartInfo(line) { UseShellExecute = true });
                        opened = true;
                    }
                }
                process.WaitForExit();
                if (!opened) throw new IOException("Python 服务未启动。");
                return process.ExitCode;
            }
        } catch (Exception e) {
            if (printUrl) Console.Error.WriteLine(e.Message);
            else MessageBox.Show(e.Message, "知行");
            return 1;
        }
    }
}
