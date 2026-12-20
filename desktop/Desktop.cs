using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace Zhixing;

sealed class Desktop : Form
{
    readonly string root = AppContext.BaseDirectory;
    readonly CancellationTokenSource lifetime = new();
    readonly WebView2 view = new() { Dock = DockStyle.Fill, Visible = false };
    readonly Label status = new() { Text = "正在启动知行…", Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter };
    readonly System.Drawing.Icon? windowIcon;
    readonly TableLayoutPanel fullscreenBar = new() { Dock = DockStyle.Top, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Visible = false, Margin = Padding.Empty };
    readonly PictureBox fullscreenBadge = new() { Anchor = AnchorStyles.None, SizeMode = PictureBoxSizeMode.Zoom, Margin = Padding.Empty };
    Rectangle restoredBounds;
    FormWindowState restoredState;
    bool fullscreen;
    Process? service;
    FileStream? workspaceLock;
    Uri? session;
    bool closing, allowClose;

    [STAThread]
    static void Main()
    {
        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Desktop());
    }

    Desktop()
    {
        Text = "知行";
        windowIcon = LoadWindowIcon();
        if (windowIcon != null) Icon = windowIcon;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.Dpi;
        var area = Screen.FromPoint(Cursor.Position).WorkingArea;
        Size = new(Math.Min(1280, area.Width), Math.Min(880, area.Height));
        MinimumSize = new(480, 320);
        CenterOn(area);
        BuildFullscreenShell();
        Load += (_, _) =>
        {
            // Use the initial monitor's actual DPI and enter fullscreen before the first paint.
            CenterOn(area);
            UpdateFullscreenBadge();
            SetFullscreen(true);
        };
        Shown += Start;
        FormClosing += SafeClose;
    }

    void BuildFullscreenShell()
    {
        fullscreenBar.Padding = new Padding(8, 3, 6, 3);
        fullscreenBar.ColumnCount = 3;
        fullscreenBar.RowCount = 1;
        fullscreenBar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        fullscreenBar.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        fullscreenBar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        fullscreenBar.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        var caption = new Label
        {
            Text = "知行", AutoSize = true, Anchor = AnchorStyles.Left,
            Margin = new Padding(4, 0, 0, 0)
        };
        var exit = new Button
        {
            Text = "退出全屏  F11", AccessibleName = "退出全屏，F11", AutoSize = true,
            MinimumSize = new Size(92, 28), Margin = Padding.Empty, FlatStyle = FlatStyle.System
        };
        exit.Click += (_, _) => SetFullscreen(false);
        fullscreenBar.Controls.Add(fullscreenBadge, 0, 0);
        fullscreenBar.Controls.Add(caption, 1, 0);
        fullscreenBar.Controls.Add(exit, 2, 0);
        var content = new Panel { Dock = DockStyle.Fill, Margin = Padding.Empty };
        content.Controls.Add(view);
        content.Controls.Add(status);
        var shell = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Margin = Padding.Empty };
        shell.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        shell.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        shell.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        shell.Controls.Add(fullscreenBar, 0, 0);
        shell.Controls.Add(content, 0, 1);
        Controls.Add(shell);
        DpiChanged += (_, _) => BeginInvoke((Action)(() =>
        {
            if (IsDisposed || Disposing) return;
            UpdateFullscreenBadge();
            if (fullscreen && WindowState == FormWindowState.Normal)
                Bounds = Screen.FromControl(this).Bounds;
        }));
    }

    void UpdateFullscreenBadge()
    {
        if (windowIcon == null) return;
        int size = Math.Max(16, (24 * DeviceDpi + 48) / 96);
        using var icon = new System.Drawing.Icon(windowIcon, size, size);
        var previous = fullscreenBadge.Image;
        fullscreenBadge.Size = new Size(size, size);
        fullscreenBadge.Image = icon.ToBitmap();
        previous?.Dispose();
    }

    void CenterOn(Rectangle area)
    {
        int w = Math.Min(Width, area.Width), h = Math.Min(Height, area.Height);
        Bounds = new Rectangle(area.Left + (area.Width - w) / 2, area.Top + (area.Height - h) / 2, w, h);
    }

    void SetFullscreen(bool value)
    {
        if (value == fullscreen || IsDisposed || Disposing || closing) return;
        SuspendLayout();
        try
        {
            if (value)
            {
                var screen = Screen.FromControl(this);
                restoredState = WindowState;
                restoredBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
                WindowState = FormWindowState.Normal;
                FormBorderStyle = FormBorderStyle.None;
                // Not Maximized: this uses the entire current display, including the work-area margin.
                Bounds = screen.Bounds;
                fullscreenBar.Visible = true;
                fullscreen = true;
            }
            else
            {
                bool returnFocus = fullscreenBar.ContainsFocus;
                fullscreenBar.Visible = false;
                FormBorderStyle = FormBorderStyle.Sizable;
                var work = Screen.FromRectangle(restoredBounds).WorkingArea;
                int width = Math.Min(restoredBounds.Width, work.Width);
                int height = Math.Min(restoredBounds.Height, work.Height);
                Bounds = new Rectangle(
                    Math.Clamp(restoredBounds.X, work.Left, work.Right - width),
                    Math.Clamp(restoredBounds.Y, work.Top, work.Bottom - height), width, height);
                if (restoredState == FormWindowState.Maximized) WindowState = FormWindowState.Maximized;
                fullscreen = false;
                if (returnFocus && view.Visible) view.Focus();
            }
        }
        finally { ResumeLayout(true); }
    }

    protected override bool ProcessCmdKey(ref Message message, Keys keyData)
    {
        if (!view.ContainsFocus)
        {
            if (keyData == Keys.F11)
            {
                // WM_KEYDOWN bit 30 is set for auto-repeat.
                if ((message.LParam.ToInt64() & (1L << 30)) == 0) SetFullscreen(!fullscreen);
                return true;
            }
            if (keyData == Keys.Escape && fullscreen) { SetFullscreen(false); return true; }
        }
        return base.ProcessCmdKey(ref message, keyData);
    }

    // WebView2 owns keyboard events while its renderer has focus; the app page sends only these two commands.
    const string FullscreenKeys = """
        (() => {
          if (window.top !== window || location.hostname !== '127.0.0.1') return;
          // Snapshot before page handlers can dismiss a dialog or close editor settings.
          const reserved = new WeakSet();
          window.addEventListener('keydown', e => {
            if (e.key === 'Escape' && (e.isComposing || e.target?.isContentEditable ||
                e.target?.closest?.('textarea,input,select,#editPrefs,[role="textbox"],[role="combobox"]') ||
                document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]'))) reserved.add(e);
          }, true);
          window.addEventListener('keydown', e => {
            if (e.defaultPrevented || e.repeat || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
            if (e.key === 'F11') {
              e.preventDefault();
              window.chrome.webview.postMessage({action:'toggleFullscreen'});
              return;
            }
            if (e.key === 'Escape' && !reserved.has(e)) {
              window.chrome.webview.postMessage({action:'exitFullscreen'});
            }
          });
        })();
        """;

    static System.Drawing.Icon? LoadWindowIcon()
    {
        // Keep the full multi-size ICO: WinForms can use its dedicated small frame.
        using var stream = typeof(Desktop).Assembly.GetManifestResourceStream("Zhixing.WindowIcon.ico");
        return stream == null ? null : new System.Drawing.Icon(stream);
    }

    protected override void Dispose(bool disposing)
    {
        // Destroy the window before releasing the Icon handle it may be using.
        var badge = disposing ? fullscreenBadge.Image : null;
        try { base.Dispose(disposing); }
        finally
        {
            badge?.Dispose();
            if (disposing) windowIcon?.Dispose();
        }
    }

    async void Start(object? sender, EventArgs args)
    {
        try
        {
            string workspace = Path.Combine(root, "workspace");
            Directory.CreateDirectory(workspace);
            try
            {
                workspaceLock = new(Path.Combine(workspace, ".desktop.lock"), FileMode.OpenOrCreate,
                    FileAccess.ReadWrite, FileShare.None);
            }
            catch (IOException)
            {
                Fail("此工作区已有知行窗口，或当前不可写。");
                return;
            }
            using var startup = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
            startup.CancelAfter(TimeSpan.FromSeconds(90));
            string profile = Path.Combine(workspace, "DesktopWebView2");
            var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: profile).WaitAsync(startup.Token);
            await view.EnsureCoreWebView2Async(environment).WaitAsync(startup.Token);
            Configure();
            await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(FullscreenKeys).WaitAsync(startup.Token);
            string python = Environment.GetEnvironmentVariable("ZHIXING_PYTHON")
                ?? Path.Combine(root, "runtime", "python.exe");
            if (!Path.IsPathFullyQualified(python) || !File.Exists(python))
            {
                Fail("请配置官方 CPython 3.13 x64 的完整路径，或将官方嵌入版放在 runtime 目录。");
                return;
            }
            var info = new ProcessStartInfo(python)
            {
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardError = true, RedirectStandardOutput = true, StandardOutputEncoding = Encoding.UTF8
            };
            foreach (var arg in new[] { "-I", "-B", "-X", "utf8", Path.Combine(root, "app", "gui.py"), "--no-browser" })
                info.ArgumentList.Add(arg);
            service = Process.Start(info) ?? throw new InvalidOperationException();
            service.ErrorDataReceived += (_, _) => { };
            service.BeginErrorReadLine();
            while (await service.StandardOutput.ReadLineAsync(startup.Token) is string line)
            {
                if (Regex.IsMatch(line, @"\Ahttp://127\.0\.0\.1:[0-9]{1,5}/#[a-f0-9]{64}\z")
                    && Uri.TryCreate(line, UriKind.Absolute, out var uri) && uri.Port > 0)
                {
                    session = uri;
                    _ = Observe(service);
                    view.CoreWebView2.Navigate(uri.AbsoluteUri);
                    return;
                }
            }
            throw new InvalidOperationException();
        }
        catch (WebView2RuntimeNotFoundException) { Fail("缺少 Microsoft Edge WebView2 Evergreen Runtime。"); }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        catch (Exception)
        {
            Stop();
            Fail("知行启动失败。请检查安装文件和工作区权限后重试。");
        }
    }

    bool Local(string value) => session != null && Uri.TryCreate(value, UriKind.Absolute, out var uri)
        && uri.Scheme == "http" && uri.Host == "127.0.0.1" && uri.Port == session.Port && uri.UserInfo.Length == 0;
    bool Page(string value) => Local(value) && new Uri(value).AbsolutePath is "/" or "/exam";

    void Configure()
    {
        var browser = view.CoreWebView2;
        browser.Settings.AreDevToolsEnabled = false;
        browser.Settings.AreBrowserAcceleratorKeysEnabled = false;
        browser.Settings.AreDefaultContextMenusEnabled = false;
        browser.Settings.IsStatusBarEnabled = false;
        browser.NewWindowRequested += (_, args) =>
        {
            args.Handled = true;
            if (!args.IsUserInitiated || !Page(browser.Source)) return;
            if (args.Uri is "https://platform.deepseek.com/api_keys"
                or "https://help.aliyun.com/zh/model-studio/get-api-key/"
                or "https://open.bigmodel.cn/usercenter/apikeys"
                or "https://platform.kimi.com/docs/get-api-key")
            {
                try { Process.Start(new ProcessStartInfo(args.Uri) { UseShellExecute = true }); }
                catch (System.ComponentModel.Win32Exception) { MessageBox.Show(this, "无法打开官方文档。"); }
            }
        };
        browser.FrameNavigationStarting += (_, args) => args.Cancel = true;
        browser.NavigationStarting += (_, args) => args.Cancel = !Page(args.Uri);
        browser.PermissionRequested += (_, args) => args.State = CoreWebView2PermissionState.Deny;
        browser.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
        browser.WebResourceRequested += (_, args) =>
        {
            string uri = args.Request.Uri;
            if (!Local(uri) && !(uri.StartsWith("blob:", StringComparison.Ordinal) && Local(uri[5..])))
                args.Response = browser.Environment.CreateWebResourceResponse(null, 403, "Forbidden", "");
        };
        browser.NavigationCompleted += (_, args) =>
        {
            if (args.IsSuccess) { status.Visible = false; view.Visible = true; }
            else if (args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
            { Stop(); Fail("无法加载练习页面。请关闭窗口后重试。"); }
        };
        browser.ProcessFailed += (_, args) =>
        {
            if (args.ProcessFailedKind is CoreWebView2ProcessFailedKind.BrowserProcessExited
                or CoreWebView2ProcessFailedKind.RenderProcessExited)
            { Stop(); Fail("窗口组件已退出。请重新打开知行。"); }
        };
        browser.WebMessageReceived += OpenRelease;
    }

    async void OpenRelease(object? sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        if (!Page(args.Source) || session == null || closing || args.WebMessageAsJson.Length > 512) return;
        try
        {
            using var document = JsonDocument.Parse(args.WebMessageAsJson);
            var message = document.RootElement;
            var action = message.GetProperty("action").GetString();
            if (action == "toggleFullscreen") { SetFullscreen(!fullscreen); return; }
            if (action == "exitFullscreen") { SetFullscreen(false); return; }
            if (action != "updateDownload") return;
            var tag = message.GetProperty("tag").GetString();
            if (tag == null || !Regex.IsMatch(tag, @"\Av?[0-9]{1,6}(\.[0-9]{1,6}){1,2}\z")) return;
            using var client = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false, UseCookies = false });
            client.Timeout = TimeSpan.FromSeconds(5);
            string origin = session.GetLeftPart(UriPartial.Authority);
            using var request = new HttpRequestMessage(HttpMethod.Post, origin + "/api");
            request.Headers.Add("Origin", origin);
            request.Headers.Add("X-Session", session.Fragment[1..]);
            request.Content = new StringContent(JsonSerializer.Serialize(new { action = "updateDownload", tag }),
                Encoding.UTF8, "application/json");
            using var response = await client.SendAsync(request, lifetime.Token);
            response.EnsureSuccessStatusCode();
            using var result = JsonDocument.Parse(await response.Content.ReadAsStringAsync(lifetime.Token));
            string? url = result.RootElement.GetProperty("url").GetString();
            if (url == null || !Regex.IsMatch(url,
                @"\Ahttps://github\.com/[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}/releases/tag/" +
                Regex.Escape(tag) + @"\z")) return;
            if (!closing && !IsDisposed) Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch (Exception exception) when (exception is JsonException or KeyNotFoundException or InvalidOperationException
            or HttpRequestException or OperationCanceledException or System.ComponentModel.Win32Exception)
        {
            if (!IsDisposed && !closing) MessageBox.Show(this, "暂时无法打开下载页。", Text);
        }
    }

    async Task Observe(Process process)
    {
        try
        {
            await process.WaitForExitAsync(lifetime.Token);
            if (IsDisposed || Disposing) return;
            if (process.ExitCode == 0) { allowClose = true; Close(); }
            else Fail("练习服务已退出。请重新打开知行。");
        }
        catch (OperationCanceledException) { }
    }

    async void SafeClose(object? sender, FormClosingEventArgs args)
    {
        if (allowClose || service == null || service.HasExited || !view.Visible)
        {
            lifetime.Cancel();
            Stop();
            view.Dispose();
            workspaceLock?.Dispose();
            return;
        }
        args.Cancel = true;
        if (closing) return;
        closing = true;
        try
        {
            await view.ExecuteScriptAsync("window.zhixingClose?.();");
            await service.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(4));
        }
        catch (TimeoutException) { }
        catch (InvalidOperationException) { }
        catch (System.Runtime.InteropServices.COMException) { }
        finally { closing = false; }
    }

    void Stop()
    {
        try { if (service != null && !service.HasExited) service.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
    }

    void Fail(string message)
    {
        if (IsDisposed || Disposing) return;
        view.Visible = false;
        status.Text = message;
        status.Visible = true;
    }
}
