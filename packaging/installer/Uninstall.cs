// Removes the installed files, the shortcuts and the registry entries. Notes and settings stay.
//   Uninstall.exe [/S]
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("CodeLens Studio 卸载程序")]
[assembly: AssemblyProduct("CodeLens Studio")]
[assembly: AssemblyVersion(Build.Version + ".0")]
[assembly: AssemblyFileVersion(Build.Version + ".0")]
[assembly: AssemblyInformationalVersion(Build.Version)]

static class Program
{
    const MessageBoxButtons Ok = MessageBoxButtons.OK;

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        bool silent = Product.Has(args, "/S");
        string folder = Product.Value(args, "/FROM=");
        try
        {
            if (folder == null) return Relaunch(silent);
            if (!Product.IsInstalled(folder)) throw new InvalidOperationException("这里没有安装 " + Product.Name + "：\n" + folder);
            string data = DataFolder();
            if (!silent)
            {
                string question = "要卸载 " + Product.Name + " 吗？\n\n读码笔记、手册副本和设置会保留在：\n" + data;
                if (MessageBox.Show(question, Product.Name, MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return 2;
            }
            Product.CloseRunning(folder);
            Product.Unregister(folder);
            Product.DeleteInstalled(folder);
            if (!silent) MessageBox.Show(Product.Name + " 已卸载。\n\n如果不再需要本机数据，可以自行删除：\n" + data, Product.Name, Ok, MessageBoxIcon.Information);
            return 0;
        }
        catch (Exception error)
        {
            if (!silent) MessageBox.Show("没有完成卸载：" + error.Message, Product.Name, Ok, MessageBoxIcon.Error);
            return 1;
        }
    }

    /// A running program cannot delete its own file, so a copy in the temporary folder does the work.
    static int Relaunch(bool silent)
    {
        string own = Application.ExecutablePath;
        string copy = Path.Combine(Path.GetTempPath(), "CodeLensStudio-Uninstall.exe");
        File.Copy(own, copy, true);
        ProcessStartInfo start = new ProcessStartInfo(copy, "\"/FROM=" + Path.GetDirectoryName(own) + "\"" + (silent ? " /S" : ""));
        start.UseShellExecute = false;
        start.WorkingDirectory = Path.GetTempPath();
        Process.Start(start);
        return 0;
    }

    static string DataFolder()
    {
        string configured = Environment.GetEnvironmentVariable("CODELENS_HOME");
        if (!string.IsNullOrEmpty(configured)) return configured;
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".codelens-studio");
    }
}
