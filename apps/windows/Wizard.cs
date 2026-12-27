using System;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Windows.Forms;
using System.Threading.Tasks;

sealed class Wizard : Form {
    readonly TextBox folder = new TextBox();
    readonly CheckBox desktop = new CheckBox(), pin = new CheckBox(), launch = new CheckBox();
    readonly Button browse = new Button(), next = new Button(), cancel = new Button();
    readonly Label note = new Label();
    readonly string link = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"AeroPattern.lnk");
    readonly bool installed, upgrade;
    bool working;

    static dynamic Shortcut(string path) {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        return shell.CreateShortcut(path);
    }
    void Place(Control c, string text, int x, int y, int w, int h) {
        c.Text = text;
        c.SetBounds(x,y,w,h);
        Controls.Add(c);
    }
    public Wizard() {
        Text = "AeroPattern  ·  安装向导";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI",10);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96,96);
        ClientSize = new Size(560,420);
        BackColor = Color.White;
        ForeColor = Color.FromArgb(21,42,65);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","AeroPattern");
        string menu = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs),"AeroPattern.lnk");
        if (File.Exists(menu)) {
            string target = Shortcut(menu).TargetPath;
            if (File.Exists(target) && String.Equals(Path.GetFileName(target),"AeroPattern.exe",StringComparison.OrdinalIgnoreCase))
                path = Path.GetDirectoryName(target);
        }
        installed = File.Exists(Path.Combine(path,"AeroPattern.exe")) &&
            Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\AeroPattern") != null;
        upgrade = installed && new Version(FileVersionInfo.GetVersionInfo(Path.Combine(path,"AeroPattern.exe")).FileVersion)
            < typeof(Wizard).Assembly.GetName().Version;
        var header = new Label {Font=new Font(Font.FontFamily,17,FontStyle.Bold), BackColor=ForeColor, ForeColor=Color.White, TextAlign=ContentAlignment.MiddleLeft};
        Place(header,"    AeroPattern     /     Windows  x64",0,0,560,76);
        Place(new Label(), upgrade ? "更新至 1.0.1  ·  修复高分屏显示，保留账号及本机记录" : installed ? "已安装  ·  可直接设置快捷方式，无需重复安装" : "安装位置  ·  仅当前用户",28,98,506,26);
        Place(folder,path,28,129,401,30);
        folder.ReadOnly = true;
        browse.Enabled = !installed;
        Place(browse,"浏览…",438,127,94,31);
        browse.Click += delegate {
            using (var dialog = new FolderBrowserDialog { Description = "选择安装目录，程序将放入 AeroPattern 子文件夹", SelectedPath=Path.GetDirectoryName(folder.Text) }) {
                if (dialog.ShowDialog(this)==DialogResult.OK) {
                    string dir = dialog.SelectedPath;
                    folder.Text = String.Equals(Path.GetFileName(dir),"AeroPattern",StringComparison.OrdinalIgnoreCase)
                        ? dir : Path.Combine(dir,"AeroPattern");
                }
            }
        };
        Place(desktop,File.Exists(link) ? "保留已有桌面快捷方式" : "创建桌面快捷方式",30,180,490,26);
        desktop.Enabled = !File.Exists(link);
        desktop.Checked = true;
        Place(launch,"完成后打开 AeroPattern",30,212,490,26);
        launch.Checked = !installed || upgrade;
        Place(pin,"引导我固定到任务栏（需要手动确认）",30,244,490,26);
        pin.CheckedChanged += delegate { if (pin.Checked) launch.Checked = true; launch.Enabled = !pin.Checked; };
        Place(note,installed ? "更换目录需先卸载。应用配置保存在安装目录之外。" :
            "自动添加开始菜单快捷方式。请选择当前用户可写的本地目录。",28,285,504,56);
        note.ForeColor = Color.SlateGray;
        Place(cancel,"取消",318,355,90,38);
        Place(next,upgrade ? "立即更新" : installed ? "应用设置" : "开始安装",420,355,112,38);
        next.FlatStyle=FlatStyle.Flat;
        next.BackColor=Color.FromArgb(0,101,153);
        next.ForeColor=Color.White;
        AcceptButton=next;
        CancelButton=cancel;
        cancel.Click += delegate { Close(); };
        FormClosing += (s,e) => e.Cancel = working;
        next.Click += async delegate {
            working = true;
            Enabled = false;
            try {
                string dir = folder.Text;
                string exe = Path.Combine(dir,"AeroPattern.exe");
                if (!installed || upgrade) {
                    if (new Uri(dir).IsUnc || dir.Length > 190 || dir.Contains("[") || dir.Contains("]"))
                        throw new IOException("请选择路径较短且不含方括号的本地目录。");
                    if (!installed && Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length > 0)
                        throw new IOException("安装目录已有文件，请选择空目录。");
                    if (upgrade && Process.GetProcessesByName("AeroPattern").Length != 0)
                        throw new IOException("请先关闭 AeroPattern 窗口，再点击立即更新。");
                    note.Text="正在安装，请稍候…";
                    int code = await Task.Run(() => Installer.Install(dir,false));
                    if (code != 0 && code != 3010) throw new IOException("Windows Installer 返回代码 " + code + "。请确认安装位置可写。");
                }
                if (!File.Exists(exe)) throw new IOException("未在目标位置找到程序，请检查系统安装记录。");
                if (desktop.Checked && !File.Exists(link)) {
                    dynamic shortcut = Shortcut(link);
                    shortcut.TargetPath = exe;
                    shortcut.WorkingDirectory = dir;
                    shortcut.Save();
                }
                if (launch.Checked) Process.Start(exe);
                MessageBox.Show(this, pin.Checked ? "请右键单击任务栏中已打开的 AeroPattern 图标，选择「固定到任务栏」。" :
                    "已完成，可从开始菜单打开 AeroPattern。", Text);
                working = false;
                Close();
            } catch (Exception ex) {
                working = false;
                Enabled = true;
                note.Text = ex.Message;
            }
        };
    }
}
