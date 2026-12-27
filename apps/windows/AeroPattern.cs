using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle("AeroPattern")]
[assembly: AssemblyVersion("1.0.1.0")]

sealed class RadarWindow : Form {
#if SMOKE
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern uint GetDpiForWindow(IntPtr window);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr GetWindowDpiAwarenessContext(IntPtr window);
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool AreDpiAwarenessContextsEqual(IntPtr context, IntPtr expected);
#endif
    const string Home = "https://crt2050618.github.io/Carol-Rail-Trans/";
    readonly WebView2 view = new WebView2();
    readonly Button retry = new Button();
    static bool Trusted(string url) {
        Uri u;
        return Uri.TryCreate(url, UriKind.Absolute, out u) && u.Scheme == "https"
            && u.IsDefaultPort && u.Host == "crt2050618.github.io" && u.UserInfo.Length == 0
            && (u.AbsolutePath == "/Carol-Rail-Trans/" || u.AbsolutePath == "/Carol-Rail-Trans/index.html");
    }
    static void Browse(string url) {
        Uri u;
        if (Uri.TryCreate(url, UriKind.Absolute, out u) && u.Scheme == "https" && u.UserInfo.Length == 0) {
            try { Process.Start(new ProcessStartInfo(u.AbsoluteUri) { UseShellExecute = true }); }
            catch (System.ComponentModel.Win32Exception) { MessageBox.Show("未找到默认浏览器"); }
        }
    }
    RadarWindow() {
        Text = "AeroPattern  ·  航班执飞规律";
        Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new System.Drawing.SizeF(96,96);
        Load += delegate {
            // Work in physical pixels on this monitor. WebView2 handles the page scale.
            var work = Screen.FromControl(this).WorkingArea;
            float scale = DeviceDpi / 96f;
            MinimumSize = new System.Drawing.Size(Math.Min(work.Width,(int)(410*scale)), Math.Min(work.Height,(int)(530*scale)));
            Size = new System.Drawing.Size(Math.Min(work.Width,(int)(1200*scale)), Math.Min(work.Height,(int)(820*scale)));
            CenterToScreen();
        };
        BackColor = System.Drawing.Color.FromArgb(7,13,24);
        view.DefaultBackgroundColor = BackColor;
        view.Dock = DockStyle.Fill;
        retry.Dock = DockStyle.Fill;
        retry.ForeColor = System.Drawing.Color.White;
        retry.FlatStyle = FlatStyle.Flat;
        retry.Text = "暂时无法连接 AeroPattern，点击重试";
        retry.Click += delegate { retry.Hide(); view.CoreWebView2.Navigate(Home); };
        retry.Visible = false;
        Controls.Add(view);
        Controls.Add(retry);
        retry.BringToFront();
        Shown += async delegate {
            try {
                var folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "AeroPattern", "Profile");
#if SMOKE
                folder = Path.Combine(Path.GetTempPath(), "AeroPatternCheck-" + Guid.NewGuid());
#endif
                var env = await CoreWebView2Environment.CreateAsync(null, folder);
                await view.EnsureCoreWebView2Async(env);
                var core = view.CoreWebView2;
                core.Settings.AreHostObjectsAllowed = false;
                core.Settings.IsWebMessageEnabled = false;
                core.Settings.UserAgent += " AeroPatternWindows/1.0.1";
                core.Settings.IsPasswordAutosaveEnabled = false;
                core.Settings.IsGeneralAutofillEnabled = false;
                core.PermissionRequested += (s,e) => e.State = CoreWebView2PermissionState.Deny;
                core.DownloadStarting += (s,e) => e.Cancel = true;
                core.NavigationStarting += (s,e) => {
                    if (Trusted(e.Uri)) return;
                    e.Cancel = true;
                    if (e.IsUserInitiated) Browse(e.Uri);
                };
                core.NewWindowRequested += (s,e) => {
                    e.Handled = true;
                    if (e.IsUserInitiated) Browse(e.Uri);
                };
                core.NavigationCompleted += (s,e) => {
                    if (!e.IsSuccess && e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                        retry.Visible = true;
                };
                core.Navigate(Home);
#if SMOKE
                for (int n=0; n<90; n++) {
                    await System.Threading.Tasks.Task.Delay(1000);
                    if (await core.ExecuteScriptAsync("!!document.querySelector('.av-hero .lib-favorite')") == "true") {
                        string pixels = await core.ExecuteScriptAsync("[devicePixelRatio,innerWidth,innerHeight]");
                        Console.WriteLine("DPI={0} PMv2={1} WebView={2}x{3} [DPR,CSS width,height]={4}",
                            GetDpiForWindow(Handle), AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(Handle),new IntPtr(-4)),
                            view.ClientSize.Width,view.ClientSize.Height,pixels);
                        double ratio = double.Parse(await core.ExecuteScriptAsync("devicePixelRatio"), System.Globalization.CultureInfo.InvariantCulture);
                        if (!AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(Handle),new IntPtr(-4))
                            || Math.Abs(ratio - GetDpiForWindow(Handle)/96.0) > 0.01
                            || Math.Abs(view.ClientSize.Width / ratio - int.Parse(await core.ExecuteScriptAsync("innerWidth"))) > 1)
                            Environment.Exit(4);
                        Console.WriteLine("WebView2 rendered flight and favorite controls (x64)");
                        Environment.Exit(0);
                    }
                }
                Environment.Exit(2);
#endif
            } catch (Exception ex) {
#if SMOKE
                Console.WriteLine(ex.GetType().Name); Environment.Exit(3);
#else
                if (MessageBox.Show("WebView2 启动失败，请检查运行时。是否打开网页版？", "AeroPattern",
                     MessageBoxButtons.YesNo) == DialogResult.Yes) Browse(Home);
                Close();
#endif
            }
        };
    }
    [STAThread] static void Main() {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var app = new RadarWindow();
#if SMOKE
        app.ShowInTaskbar = false; app.Opacity = 0;
#endif
        Application.Run(app);
    }
}
