// Shared by Setup.exe and Uninstall.exe. Compiled with the C# 5 compiler that is part of Windows.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32;

static class Product
{
    public const string Name = "CodeLens Studio";
    public const string Exe = "CodeLensStudio.exe";
    public const string Uninstaller = "Uninstall.exe";
    /// Lists every installed file. Only these are ever deleted, and a folder without it is not ours.
    public const string Manifest = "install.manifest";
    const string Id = "CodeLensStudio";
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + Id;
    static readonly string[] Verbs =
    {
        @"Software\Classes\Directory\shell\" + Id,
        @"Software\Classes\Directory\Background\shell\" + Id,
    };

    [DllImport("shell32.dll")]
    static extern void SHChangeNotify(int change, uint flags, IntPtr first, IntPtr second);

    public static string DefaultFolder()
    {
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallKey))
        {
            string known = key == null ? null : key.GetValue("InstallLocation") as string;
            if (!string.IsNullOrEmpty(known) && IsInstalled(known)) return known;
        }
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return Path.Combine(local, "Programs", Name);
    }

    public static bool IsInstalled(string folder)
    {
        return File.Exists(Path.Combine(folder, Manifest));
    }

    public static string InstalledVersion(string folder)
    {
        string exe = Path.Combine(folder, Exe);
        return IsInstalled(folder) && File.Exists(exe) ? FileVersionInfo.GetVersionInfo(exe).ProductVersion : null;
    }

    // ---- running copies ---------------------------------------------------------------------------

    static bool IsRunning(string folder)
    {
        string prefix = Path.GetFullPath(folder).TrimEnd('\\') + "\\";
        foreach (Process process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(Exe)))
        {
            try
            {
                if (process.MainModule.FileName.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) return true;
            }
            catch (Win32Exception) { }          // belongs to another user
            catch (InvalidOperationException) { } // has just ended
            finally
            {
                process.Dispose();
            }
        }
        return false;
    }

    /// Ask the running application to close. It is never killed, so nothing it is saving gets lost.
    public static void CloseRunning(string folder)
    {
        if (!IsRunning(folder)) return;
        ProcessStartInfo start = new ProcessStartInfo(Path.Combine(folder, Exe), "--quit");
        start.UseShellExecute = false;
        int exitCode;
        using (Process quit = Process.Start(start))
        {
            quit.WaitForExit(20000);
            exitCode = quit.HasExited ? quit.ExitCode : -1;
        }
        int polls = exitCode == 0 ? 100 : 5;
        for (int i = 0; i < polls && IsRunning(folder); i++) Thread.Sleep(200);
        if (IsRunning(folder))
            throw new InvalidOperationException(Name + " 仍在运行。请先关闭它的窗口，然后重试。");
    }

    // ---- files ------------------------------------------------------------------------------------

    /// Virus scanners open new files for a moment, and a program that has just ended keeps its own for a while.
    public static void Retry(Action action)
    {
        for (int attempt = 0; ; attempt++)
        {
            try
            {
                action();
                return;
            }
            catch (IOException)
            {
                if (attempt == 40) throw;
            }
            catch (UnauthorizedAccessException)
            {
                if (attempt == 40) throw;
            }
            Thread.Sleep(250);
        }
    }

    public static List<string> ReadManifest(string folder)
    {
        List<string> files = new List<string>();
        string root = Path.GetFullPath(folder).TrimEnd('\\') + "\\";
        foreach (string line in File.ReadAllLines(Path.Combine(folder, Manifest), Encoding.UTF8))
        {
            if (line.Length == 0) continue;
            string path = Path.GetFullPath(Path.Combine(root, line));
            if (path.StartsWith(root, StringComparison.OrdinalIgnoreCase)) files.Add(path);
        }
        return files;
    }

    /// Delete the installed files and then every folder this leaves empty. Files of the user stay.
    public static void DeleteInstalled(string folder, bool keepUninstaller = false)
    {
        HashSet<string> folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        string root = Path.GetFullPath(folder).TrimEnd('\\');
        string uninstallerPath = Path.Combine(root, Uninstaller);
        foreach (string file in ReadManifest(folder))
        {
            if (keepUninstaller && string.Equals(file, uninstallerPath, StringComparison.OrdinalIgnoreCase)) continue;
            if (File.Exists(file))
            {
                string installed = file;
                Retry(delegate
                {
                    if (File.Exists(installed))
                    {
                        File.SetAttributes(installed, FileAttributes.Normal);
                        File.Delete(installed);
                    }
                });
            }
            for (string parent = Path.GetDirectoryName(file); parent.Length > root.Length; parent = Path.GetDirectoryName(parent))
                folders.Add(parent);
        }
        string manifestPath = Path.Combine(root, Manifest);
        Retry(delegate
        {
            if (File.Exists(manifestPath))
            {
                File.SetAttributes(manifestPath, FileAttributes.Normal);
                File.Delete(manifestPath);
            }
        });
        List<string> deepest = new List<string>(folders);
        deepest.Sort(delegate(string a, string b) { return b.Length.CompareTo(a.Length); });
        deepest.Add(root);
        foreach (string path in deepest)
        {
            string empty = path;
            if (Directory.Exists(empty) && Directory.GetFileSystemEntries(empty).Length == 0)
                Retry(delegate { Directory.Delete(empty); });
        }
    }

    // ---- shortcuts and registry ---------------------------------------------------------------------

    static string ShortcutPath(Environment.SpecialFolder place)
    {
        return Path.Combine(Environment.GetFolderPath(place), Name + ".lnk");
    }

    static dynamic Shell()
    {
        return Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
    }

    static void CreateShortcut(Environment.SpecialFolder place, string folder)
    {
        dynamic link = Shell().CreateShortcut(ShortcutPath(place));
        link.TargetPath = Path.Combine(folder, Exe);
        link.WorkingDirectory = folder;
        link.Description = "沿真实调用顺序阅读嵌入式与系统代码";
        link.Save();
    }

    /// A shortcut of the same name can belong to another copy, for example one made by start.ps1.
    static bool OwnsShortcut(Environment.SpecialFolder place, string folder)
    {
        try
        {
            string path = ShortcutPath(place);
            if (!File.Exists(path)) return false;
            string target = Shell().CreateShortcut(path).TargetPath;
            return string.Equals(target, Path.Combine(folder, Exe), StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception)
        {
            return false;
        }
    }

    static void DeleteShortcut(Environment.SpecialFolder place, string folder)
    {
        if (OwnsShortcut(place, folder)) File.Delete(ShortcutPath(place));
    }

    public static void Register(string folder, string version, long bytes, bool desktop, bool explorer)
    {
        string exe = Path.Combine(folder, Exe);
        CreateShortcut(Environment.SpecialFolder.Programs, folder);
        if (desktop) CreateShortcut(Environment.SpecialFolder.DesktopDirectory, folder);
        else DeleteShortcut(Environment.SpecialFolder.DesktopDirectory, folder);
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallKey))
        {
            string uninstall = "\"" + Path.Combine(folder, Uninstaller) + "\"";
            key.SetValue("DisplayName", Name);
            key.SetValue("DisplayVersion", version);
            key.SetValue("DisplayIcon", exe);
            key.SetValue("Publisher", Name);
            key.SetValue("InstallLocation", folder);
            key.SetValue("UninstallString", uninstall);
            key.SetValue("QuietUninstallString", uninstall + " /S");
            key.SetValue("EstimatedSize", (int)(bytes / 1024), RegistryValueKind.DWord);
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
        foreach (string verb in Verbs)
        {
            if (!explorer)
            {
                if (OwnsVerb(verb, folder)) Registry.CurrentUser.DeleteSubKeyTree(verb, false);
                continue;
            }
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(verb))
            {
                key.SetValue(null, "用 " + Name + " 打开");
                key.SetValue("Icon", exe);
                using (RegistryKey command = key.CreateSubKey("command"))
                    command.SetValue(null, "\"" + exe + "\" \"%V\"");
            }
        }
        SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
    }

    static bool OwnsVerb(string verb, string folder)
    {
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(verb))
        {
            string icon = key == null ? null : key.GetValue("Icon") as string;
            return string.Equals(icon, Path.Combine(folder, Exe), StringComparison.OrdinalIgnoreCase);
        }
    }

    public static bool HasExplorerVerb(string folder)
    {
        return OwnsVerb(Verbs[0], folder);
    }

    public static bool HasDesktopShortcut(string folder)
    {
        return OwnsShortcut(Environment.SpecialFolder.DesktopDirectory, folder);
    }

    public static void Unregister(string folder)
    {
        DeleteShortcut(Environment.SpecialFolder.Programs, folder);
        DeleteShortcut(Environment.SpecialFolder.DesktopDirectory, folder);
        foreach (string verb in Verbs)
            if (OwnsVerb(verb, folder)) Registry.CurrentUser.DeleteSubKeyTree(verb, false);
        string location = null;
        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallKey))
            if (key != null) location = key.GetValue("InstallLocation") as string;
        if (string.Equals(location, folder, StringComparison.OrdinalIgnoreCase))
            Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
        SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
    }

    // ---- command line -------------------------------------------------------------------------------

    public static bool Has(string[] args, string name)
    {
        return Array.Exists(args, delegate(string a) { return a.Equals(name, StringComparison.OrdinalIgnoreCase); });
    }

    public static string Value(string[] args, string prefix)
    {
        string found = Array.Find(args, delegate(string a) { return a.StartsWith(prefix, StringComparison.OrdinalIgnoreCase); });
        return found == null ? null : found.Substring(prefix.Length).Trim('"');
    }
}
