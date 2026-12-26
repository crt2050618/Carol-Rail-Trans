using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using System.Security.Cryptography;
[assembly: AssemblyTitle("AeroPattern Setup")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Installer {
    [STAThread]
    static int Main(string[] args) {
        bool verify = args.Length == 1 && args[0] == "/verify";
        if (verify) return Install("", true);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Wizard());
        return 0;
    }
    public static int Install(string folder,bool verify) {
        string dir = Path.Combine(Path.GetTempPath(), "AeroPattern-" + Guid.NewGuid());
        string file = Path.Combine(dir, "AeroPattern.msi");
        try {
            var assembly = Assembly.GetExecutingAssembly();
            using (var msi = assembly.GetManifestResourceStream("package.msi"))
            using (var sha = SHA256.Create())
            using (var digest = new StreamReader(assembly.GetManifestResourceStream("digest.txt"))) {
                var hash = BitConverter.ToString(sha.ComputeHash(msi)).Replace("-", "");
                if (!hash.Equals(digest.ReadLine(), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("安装包校验失败。");
                if (verify) return 0;
                Directory.CreateDirectory(dir);
                msi.Position = 0;
                using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write))
                    msi.CopyTo(output);
            }
            var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"msiexec.exe"),
                "/i \"" + file + "\" APPDIR=\"" + folder + "\" /passive /norestart") { UseShellExecute = false };
            using (var process = Process.Start(info)) {
                process.WaitForExit();
                int code = process.ExitCode;
                return code;
            }
        } catch (Exception ex) {
            if (!verify) MessageBox.Show(ex.Message, "AeroPattern 安装失败");
            return 1;
        } finally {
            try { if (File.Exists(file)) File.Delete(file); if (Directory.Exists(dir)) Directory.Delete(dir); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}
