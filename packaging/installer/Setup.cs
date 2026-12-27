// Installs for the current user, without administrator rights.
//   Setup.exe                          show the window
//   Setup.exe /S [/D=folder] [/NODESKTOP] [/NOEXPLORER]    install silently; the exit code is 0 on success
//                                      an update leaves the shortcut and the menu entry as they are
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("CodeLens Studio 安装程序")]
[assembly: AssemblyProduct("CodeLens Studio")]
[assembly: AssemblyVersion(Build.Version + ".0")]
[assembly: AssemblyFileVersion(Build.Version + ".0")]
[assembly: AssemblyInformationalVersion(Build.Version)]

static class Installer
{
    static Stream Payload()
    {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip");
    }

    public static long Size()
    {
        using (ZipArchive zip = new ZipArchive(Payload()))
        {
            long total = 0;
            foreach (ZipArchiveEntry entry in zip.Entries) total += entry.Length;
            return total;
        }
    }

    /// Never install into a folder with unrelated files: a folder of our own is created inside it.
    public static string Resolve(string chosen)
    {
        string folder = Path.GetFullPath(chosen.Trim().Trim('"'));
        if (folder.Length > 3) folder = folder.TrimEnd('\\');
        bool empty = !Directory.Exists(folder) || Directory.GetFileSystemEntries(folder).Length == 0;
        bool root = Path.GetPathRoot(folder) == folder;
        return Product.IsInstalled(folder) || (empty && !root) ? folder : Path.Combine(folder, Product.Name);
    }

    public static void Install(string folder, bool desktop, bool explorer, Action<int> progress)
    {
        if (!Environment.Is64BitOperatingSystem) throw new InvalidOperationException("需要 64 位 Windows。");
        if (Directory.Exists(folder) && !Product.IsInstalled(folder) && Directory.GetFileSystemEntries(folder).Length > 0)
            throw new InvalidOperationException("这个文件夹里有其他文件，请另选一个位置：\n" + folder);
        long size = Size();
        if (!folder.StartsWith(@"\\"))
        {
            try
            {
                DriveInfo drive = new DriveInfo(Path.GetPathRoot(folder));
                if (drive.AvailableFreeSpace < size * 11 / 10)
                    throw new IOException("磁盘空间不足，至少需要 " + size / 1048576 * 11 / 10 + " MB。");
            }
            catch (ArgumentException) { }
        }

        // The new version is unpacked beside the old one, which stays complete until the last moment.
        // The names are unique, so that nothing that was there before can be hit when they are deleted.
        string id = Guid.NewGuid().ToString("N").Substring(0, 8);
        string staging = folder + ".new-" + id, previous = folder + ".old-" + id;
        try
        {
            Unpack(staging, size, progress);
            Product.CloseRunning(folder);
            bool upgrade = Product.IsInstalled(folder);
            if (upgrade) Move(folder, previous);
            else if (Directory.Exists(folder)) Product.Retry(delegate { Directory.Delete(folder); });
            try
            {
                Move(staging, folder);
            }
            catch
            {
                if (upgrade) Move(previous, folder);
                throw;
            }
            if (upgrade)
            {
                try
                {
                    Product.DeleteInstalled(previous);
                    if (Directory.Exists(previous)) KeepUserFiles(previous, folder);
                }
                catch { }
            }
        }
        finally
        {
            if (Directory.Exists(staging))
            {
                try { Directory.Delete(staging, true); } catch { }
            }
        }
        Product.Register(folder, Build.Version, size, desktop, explorer);
        progress(100);
    }

    static void Unpack(string target, long size, Action<int> progress)
    {
        string root = Directory.CreateDirectory(target).FullName + "\\";
        List<string> names = new List<string>();
        byte[] buffer = new byte[1 << 16];
        long done = 0;
        using (ZipArchive zip = new ZipArchive(Payload()))
        {
            foreach (ZipArchiveEntry entry in zip.Entries)
            {
                string path = Path.GetFullPath(Path.Combine(root, entry.FullName));
                if (!path.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException(entry.FullName);
                if (entry.Name.Length == 0) continue;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (Stream source = entry.Open())
                using (FileStream file = File.Create(path))
                {
                    int count;
                    while ((count = source.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        file.Write(buffer, 0, count);
                        done += count;
                        progress((int)(done * 95 / size));
                    }
                }
                names.Add(path.Substring(root.Length));
            }
        }
        File.WriteAllLines(Path.Combine(target, Product.Manifest), names, Encoding.UTF8);
    }

    static void Move(string from, string to)
    {
        Product.Retry(delegate { Directory.Move(from, to); });
    }

    static void KeepUserFiles(string previous, string folder)
    {
        foreach (string file in Directory.GetFiles(previous, "*", SearchOption.AllDirectories))
        {
            string target = Path.Combine(folder, file.Substring(previous.Length + 1));
            if (File.Exists(target)) continue;
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            File.Move(file, target);
        }
        if (Directory.GetFiles(previous, "*", SearchOption.AllDirectories).Length == 0) Directory.Delete(previous, true);
    }
}

class SetupWindow : Form
{
    readonly TextBox folder = new TextBox();
    readonly CheckBox desktop = new CheckBox(), explorer = new CheckBox(), launch = new CheckBox();
    readonly ProgressBar bar = new ProgressBar();
    readonly Label status = new Label(), title = new Label(), detail = new Label();
    readonly Button browse = new Button(), action = new Button(), cancel = new Button();
    bool working, finished;

    public SetupWindow(string chosen = null)
    {
        string initial = !string.IsNullOrEmpty(chosen) ? Installer.Resolve(chosen) : Product.DefaultFolder();
        string installed = Product.InstalledVersion(initial);
        // The sizes below are for 96 dpi. They are scaled once, when the layout resumes with all controls present.
        SuspendLayout();
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        Font = new Font("Microsoft YaHei UI", 9f);
        Text = Product.Name + " 安装程序";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        ClientSize = new Size(520, 300);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;

        title.Text = (installed == null ? "安装 " : "更新 ") + Product.Name + " " + Build.Version;
        title.Font = new Font(Font.FontFamily, 15f);
        title.Location = new Point(23, 20);
        detail.ForeColor = Color.FromArgb(77, 91, 99);
        detail.Text = installed == null
            ? "只为当前用户安装，不需要管理员权限。占用约 " + Installer.Size() / 1048576 + " MB。"
            : "已安装 " + installed + "。项目、笔记和设置会保留。";
        detail.Location = new Point(25, 56);
        Label caption = new Label();
        caption.Text = "安装位置(&L)";
        caption.Location = new Point(25, 92);
        folder.Text = initial;
        folder.ReadOnly = installed != null;
        folder.SetBounds(26, 114, 384, 24);
        browse.Text = "浏览(&B)…";
        browse.Enabled = installed == null;
        browse.SetBounds(418, 112, 78, 28);
        browse.Click += Browse;
        desktop.Text = "创建桌面快捷方式(&D)";
        desktop.Checked = installed == null || Product.HasDesktopShortcut(initial);
        desktop.SetBounds(26, 152, 460, 24);
        explorer.Text = "在文件夹的右键菜单中加入“用 " + Product.Name + " 打开”(&E)";
        explorer.Checked = installed == null || Product.HasExplorerVerb(initial);
        explorer.SetBounds(26, 178, 460, 24);
        launch.Text = "立即启动(&R)";
        launch.Checked = true;
        launch.Visible = false;
        launch.SetBounds(26, 152, 460, 24);
        bar.SetBounds(26, 216, 470, 10);
        bar.Visible = false;
        status.ForeColor = Color.FromArgb(77, 91, 99);
        status.Location = new Point(25, 254);
        action.Text = installed == null ? "安装(&I)" : "更新(&I)";
        action.SetBounds(318, 248, 86, 30);
        action.Click += Act;
        cancel.Text = "取消";
        cancel.SetBounds(412, 248, 86, 30);
        cancel.Click += delegate { Close(); };
        // A label with a fixed size covers its neighbours on a scaled display.
        foreach (Label label in new Label[] { title, detail, caption, status }) label.AutoSize = true;
        AcceptButton = action;
        CancelButton = cancel;
        // The order here is the order of the Tab key.
        Controls.AddRange(new Control[] { title, detail, caption, folder, browse, desktop, explorer, launch, bar, status, action, cancel });
        FormClosing += delegate(object sender, FormClosingEventArgs args) { args.Cancel = working; };
        ResumeLayout(false);
        PerformLayout();
    }

    protected override void OnShown(EventArgs args)
    {
        base.OnShown(args);
        action.Focus();
    }

    void Browse(object sender, EventArgs args)
    {
        using (FolderBrowserDialog dialog = new FolderBrowserDialog())
        {
            dialog.Description = "选择安装位置";
            if (dialog.ShowDialog(this) == DialogResult.OK) folder.Text = Installer.Resolve(dialog.SelectedPath);
        }
    }

    void Act(object sender, EventArgs args)
    {
        if (finished)
        {
            if (launch.Checked) Process.Start(Path.Combine(folder.Text, Product.Exe));
            Close();
            return;
        }
        string target;
        try
        {
            target = Installer.Resolve(folder.Text);
        }
        catch (Exception error)
        {
            MessageBox.Show(this, "安装位置无效：" + error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }
        folder.Text = target;
        bool onDesktop = desktop.Checked, inExplorer = explorer.Checked;
        SetWorking(true);
        int shown = -1;
        Thread worker = new Thread(delegate()
        {
            Exception failure = null;
            try
            {
                Installer.Install(target, onDesktop, inExplorer, delegate(int percent)
                {
                    if (percent == shown) return;
                    shown = percent;
                    BeginInvoke(new Action(delegate { bar.Value = percent; }));
                });
            }
            catch (Exception error)
            {
                failure = error;
            }
            BeginInvoke(new Action(delegate { Done(failure); }));
        });
        worker.SetApartmentState(ApartmentState.STA); // for the shortcuts, which are COM objects
        worker.Start();
    }

    void SetWorking(bool value)
    {
        working = value;
        foreach (Control control in new Control[] { folder, browse, desktop, explorer, action, cancel }) control.Enabled = !value;
        bar.Visible = value;
        status.Text = value ? "正在安装…" : "";
    }

    void Done(Exception failure)
    {
        SetWorking(false);
        if (failure != null)
        {
            browse.Enabled = !folder.ReadOnly;
            MessageBox.Show(this, "没有安装成功：" + failure.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        finished = true;
        title.Text = Product.Name + " " + Build.Version + " 已安装";
        detail.Text = "可以从开始菜单打开它。卸载在 Windows 的“设置 > 应用”中进行。";
        folder.ReadOnly = true;
        browse.Visible = desktop.Visible = explorer.Visible = cancel.Visible = false;
        launch.Visible = true;
        action.Text = "完成(&F)";
        action.Location = cancel.Location;
        action.Focus();
    }
}

static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        if (Product.Has(args, "/S"))
        {
            try
            {
                string target = Installer.Resolve(Product.Value(args, "/D=") ?? Product.DefaultFolder());
                // An update keeps what the user has chosen or removed since.
                bool first = !Product.IsInstalled(target);
                bool desktop = !Product.Has(args, "/NODESKTOP") && (first || Product.HasDesktopShortcut(target));
                bool explorer = !Product.Has(args, "/NOEXPLORER") && (first || Product.HasExplorerVerb(target));
                Installer.Install(target, desktop, explorer, delegate { });
                if (Product.Has(args, "/AUTORESTART"))
                {
                    ProcessStartInfo relaunch = new ProcessStartInfo(Path.Combine(target, Product.Exe));
                    relaunch.WorkingDirectory = target;
                    relaunch.UseShellExecute = true;
                    Process.Start(relaunch);
                }
                return 0;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                return 1;
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new SetupWindow(Product.Value(args, "/D=")));
        return 0;
    }
}
