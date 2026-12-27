// Per-user installer and uninstaller for PDF Desk. No admin rights needed.
// Built twice from this file: with the app inside (Setup) and with UNINSTALLER defined.
//   PDF Desk Setup.exe [/quiet] [/nodesktop] [/dir="folder"]
//   PDF Desk Setup.exe /update=<process id>   started by PDF Desk itself: wait for it to close, update, reopen it
//   Uninstall.exe      [/quiet]
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("PDF Desk Setup")]
[assembly: AssemblyProduct("PDF Desk")]

static class Program
{
    const string App = "PDF Desk", ProgId = "PDFDesk.Document";
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\PDF Desk";
    const string ExeClass = @"Software\Classes\Applications\PDF Desk.exe";
    const string Manifest = "installed-files.txt";

    [DllImport("shell32.dll")]
    static extern void SHChangeNotify(int id, uint flags, IntPtr a, IntPtr b);

    static string startMenu = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), App + ".lnk");
    static string desktop = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), App + ".lnk");

    [STAThread]
    static int Main(string[] args)
    {
        bool quiet = false, noDesktop = false;
        string dir = null, remove = null;
        int updating = 0;
        foreach (string a in args)
        {
            if (a == "/quiet") quiet = true;
            else if (a == "/nodesktop") noDesktop = true;
            else if (a.StartsWith("/dir=")) dir = Path.GetFullPath(a.Substring(5));
            else if (a.StartsWith("/update=")) int.TryParse(a.Substring(8), out updating);
            else if (a.StartsWith("/remove=")) remove = Path.GetFullPath(a.Substring(8));
        }
        Application.EnableVisualStyles();
        try
        {
#if UNINSTALLER
            return Uninstall(quiet, remove);
#else
            if (dir == null) dir = InstalledDir() ?? Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", App);
            if (quiet) { Install(dir, !noDesktop, null); return 0; }
            Application.Run(new SetupForm(dir, updating));
            return SetupForm.Done ? 0 : 1;
#endif
        }
        catch (Exception e)
        {
            if (quiet) Console.Error.WriteLine(e.Message);
            else MessageBox.Show(e.Message, App, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
    }

    public static string InstalledDir()
    {
        using (RegistryKey k = Registry.CurrentUser.OpenSubKey(UninstallKey))
        {
            string d = k == null ? null : k.GetValue("InstallLocation") as string;
            return d != null && File.Exists(Path.Combine(d, Manifest)) ? d : null;
        }
    }

    public static bool HasDesktopIcon() { return File.Exists(desktop); }

    public static void WaitFor(int process)
    {
        try { using (Process p = Process.GetProcessById(process)) p.WaitForExit(60000); }
        catch (ArgumentException) { }  // already gone
    }

    public static void OpenApp(string dir)
    {
        string exe = Path.Combine(dir, App + ".exe");
        Process.Start(new ProcessStartInfo(exe) { UseShellExecute = false, WorkingDirectory = dir });
    }

    static void RequireClosed(string dir)
    {
        string exe = Path.Combine(dir, App + ".exe");
        if (!File.Exists(exe)) return;
        try { using (File.Open(exe, FileMode.Open, FileAccess.ReadWrite, FileShare.None)) { } }
        catch (IOException) { throw new Exception("PDF Desk is open. Save your work, close it, and try again."); }
    }

    // Deletes only what an earlier install wrote, so files the user put here survive.
    static void RemoveFiles(string dir)
    {
        string list = Path.Combine(dir, Manifest), root = Path.GetFullPath(dir) + Path.DirectorySeparatorChar;
        if (!File.Exists(list)) return;
        var folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string line in File.ReadAllLines(list))
        {
            if (line.Trim() == "") continue;
            string path = Path.GetFullPath(Path.Combine(dir, line));
            if (!path.StartsWith(root, StringComparison.OrdinalIgnoreCase)) continue;
            if (File.Exists(path)) File.Delete(path);
            for (string d = Path.GetDirectoryName(path); d.Length >= root.Length; d = Path.GetDirectoryName(d)) folders.Add(d);
        }
        File.Delete(list);
        var ordered = new List<string>(folders);
        ordered.Sort((a, b) => b.Length - a.Length);
        ordered.Add(dir);
        foreach (string d in ordered)
            if (Directory.Exists(d) && Directory.GetFileSystemEntries(d).Length == 0) Directory.Delete(d);
    }

    static void Set(string key, string name, object value)
    {
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(key)) k.SetValue(name, value);
    }

#if !UNINSTALLER
    public static void Install(string dir, bool desktopIcon, Action<int> progress)
    {
        if (File.Exists(dir) || Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length > 0
            && !File.Exists(Path.Combine(dir, Manifest)))
            throw new Exception("The folder already contains other files:\n" + dir);
        RequireClosed(dir);
        RemoveFiles(dir);
        Directory.CreateDirectory(dir);
        string exe = Path.Combine(dir, App + ".exe");
        long total = 0;
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        using (var zip = new ZipArchive(s, ZipArchiveMode.Read))
        {
            // The list goes first, so an interrupted install can still be repaired or removed.
            var names = new List<string>();
            foreach (var e in zip.Entries) names.Add(e.FullName);
            File.WriteAllLines(Path.Combine(dir, Manifest), names.ToArray());
            int n = 0;
            foreach (var e in zip.Entries)
            {
                string target = Path.Combine(dir, e.FullName.Replace('/', '\\'));
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                e.ExtractToFile(target, true);
                total += e.Length;
                if (progress != null) progress(++n * 100 / zip.Entries.Count);
            }
        }
        Shortcut(startMenu, exe);
        if (desktopIcon) Shortcut(desktop, exe);
        Register(dir, exe, total);
    }

    static void Shortcut(string link, string exe)
    {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic s = shell.CreateShortcut(link);
        s.TargetPath = exe;
        s.WorkingDirectory = Path.GetDirectoryName(exe);
        s.Description = "View and edit PDF files";
        s.Save();
    }

    static void Register(string dir, string exe, long size)
    {
        string open = "\"" + exe + "\" \"%1\"", icon = "\"" + exe + "\",0";
        string cls = @"Software\Classes\" + ProgId, cap = @"Software\PDF Desk\Capabilities";
        Set(cls, "", "PDF document");
        Set(cls + @"\DefaultIcon", "", icon);
        Set(cls + @"\shell\open\command", "", open);
        Set(@"Software\Classes\.pdf\OpenWithProgids", ProgId, "");
        Set(ExeClass, "FriendlyAppName", App);
        Set(ExeClass + @"\shell\open\command", "", open);
        Set(ExeClass + @"\SupportedTypes", ".pdf", "");
        Set(cap, "ApplicationName", App);
        Set(cap, "ApplicationDescription", "View and edit PDF files");
        Set(cap, "ApplicationIcon", icon);
        Set(cap + @"\FileAssociations", ".pdf", ProgId);
        Set(@"Software\RegisteredApplications", App, cap);
        string un = "\"" + Path.Combine(dir, "Uninstall.exe") + "\"";
        Set(UninstallKey, "DisplayName", App);
        Set(UninstallKey, "DisplayVersion", Info.Version);
        Set(UninstallKey, "Publisher", Info.Author);
        Set(UninstallKey, "DisplayIcon", exe);
        Set(UninstallKey, "InstallLocation", dir);
        Set(UninstallKey, "UninstallString", un);
        Set(UninstallKey, "QuietUninstallString", un + " /quiet");
        Set(UninstallKey, "EstimatedSize", (int)(size / 1024));
        Set(UninstallKey, "NoModify", 1);
        Set(UninstallKey, "NoRepair", 1);
        SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
    }

    // Windows lets only the user pick a default app; this opens the page where they do it.
    public static void OpenDefaults()
    {
        Process.Start(new ProcessStartInfo("ms-settings:defaultapps?registeredAppUser=PDF%20Desk") { UseShellExecute = true });
    }
#else
    static int Uninstall(bool quiet, string remove)
    {
        if (remove == null)
        {
            // A running program cannot delete itself, so continue from a copy in the temp folder.
            string here = Path.GetDirectoryName(Application.ExecutablePath);
            if (!File.Exists(Path.Combine(here, Manifest))) throw new Exception("PDF Desk is not installed in this folder.");
            RequireClosed(here);
            if (!quiet && MessageBox.Show("Remove PDF Desk from this PC?\n\nYour PDF files are not touched. The app settings and any saved signature are deleted.", App,
                    MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return 1;
            string copy = Path.Combine(Path.GetTempPath(), "PDF Desk Uninstall " + Guid.NewGuid().ToString("N") + ".exe");
            File.Copy(Application.ExecutablePath, copy);
            Process.Start(new ProcessStartInfo(copy, "/remove=\"" + here + "\"" + (quiet ? " /quiet" : "")) { UseShellExecute = false });
            return 0;
        }
        for (int i = 0; ; i++)  // wait for the first copy to exit
        {
            try { File.Delete(Path.Combine(remove, "Uninstall.exe")); break; }
            catch (UnauthorizedAccessException) { if (i > 50) throw; Thread.Sleep(200); }
            catch (IOException) { if (i > 50) throw; Thread.Sleep(200); }
        }
        RemoveFiles(remove);
        foreach (string link in new[] { startMenu, desktop }) if (File.Exists(link)) File.Delete(link);
        foreach (string key in new[] { @"Software\Classes\" + ProgId, ExeClass, @"Software\PDF Desk", UninstallKey })
            Registry.CurrentUser.DeleteSubKeyTree(key, false);
        foreach (var kv in new[] { new[] { @"Software\Classes\.pdf\OpenWithProgids", ProgId }, new[] { @"Software\RegisteredApplications", App } })
            using (RegistryKey k = Registry.CurrentUser.OpenSubKey(kv[0], true))
                if (k != null) k.DeleteValue(kv[1], false);
        string signature = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), App, App, "signature.png");
        if (File.Exists(signature)) File.Delete(signature);
        SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
        if (!quiet) MessageBox.Show("PDF Desk was removed.", App, MessageBoxButtons.OK, MessageBoxIcon.Information);
        return 0;
    }
#endif
}

#if !UNINSTALLER
class SetupForm : Form
{
    public static bool Done;
    static readonly Color Dark = Color.FromArgb(0x1d, 0x20, 0x24), Lime = Color.FromArgb(0xcc, 0xff, 0x00),
        Grey = Color.FromArgb(0x5d, 0x67, 0x76);
    Label title, text;
    CheckBox icon = new CheckBox();
    ProgressBar bar = new ProgressBar();
    Button ok = new Button(), cancel = new Button();
    bool working, update = Program.InstalledDir() != null;

    static Image Picture(string name)
    {
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(name)) return new Bitmap(s);
    }

    static Label Put(Control parent, string s, int x, int y, int w, int h, string font, float size, Color color)
    {
        var l = new Label { Text = s, Font = new Font(font, size), ForeColor = color, UseMnemonic = false };
        l.SetBounds(x, y, w, h);
        parent.Controls.Add(l);
        return l;
    }

    static void Put(Control parent, string picture, int x, int y, int size, string about)
    {
        var p = new PictureBox { Image = Picture(picture), SizeMode = PictureBoxSizeMode.Zoom, AccessibleName = about };
        p.SetBounds(x, y, size, size);
        parent.Controls.Add(p);
    }

    public SetupForm(string dir, int updating)
    {
        Text = "PDF Desk Setup";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Segoe UI", 9.5f);
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(560, 430);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;

        var head = new Panel { BackColor = Dark };
        head.SetBounds(0, 0, 560, 104);
        Controls.Add(head);
        Put(head, "app.png", 24, 20, 64, "PDF Desk");
        Put(head, "PDF Desk", 102, 20, 430, 36, "Segoe UI Semibold", 18f, Color.White);
        Put(head, "Version " + Info.Version, 105, 60, 430, 22, "Segoe UI", 9.5f, Lime);

        title = Put(this, update ? "Update PDF Desk" : "Install PDF Desk", 24, 122, 512, 28, "Segoe UI Semibold", 13f, Dark);
        text = Put(this, "A light PDF viewer and editor. View, edit, comment, sign, merge, split, protect and convert PDFs. " +
                   "Your files stay on this PC.\n\nIt will be " + (update ? "updated" : "installed for you only") + " in:\n" + dir,
                   24, 154, 512, 104, "Segoe UI", 9.5f, Dark);
        icon.SetBounds(26, 266, 400, 26);
        icon.Text = "Add a desktop shortcut";
        icon.Checked = true;
        bar.SetBounds(26, 272, 508, 14);
        bar.Visible = false;
        ok.SetBounds(292, 312, 142, 34);
        ok.Text = update ? "Update" : "Install";
        ok.FlatStyle = FlatStyle.Flat;
        ok.BackColor = Lime;
        ok.ForeColor = Dark;
        ok.FlatAppearance.BorderColor = Color.FromArgb(0x9c, 0xc4, 0x00);
        cancel.SetBounds(444, 312, 90, 34);
        cancel.Text = "Cancel";
        Controls.AddRange(new Control[] { icon, bar, ok, cancel });

        var line = new Panel { BackColor = Color.FromArgb(0xd5, 0xd9, 0xe0) };
        line.SetBounds(0, 364, 560, 1);
        Controls.Add(line);
        Put(this, "logo.png", 24, 375, 44, "Logo of " + Info.Author);
        Put(this, "Made by " + Info.Author, 78, 376, 450, 22, "Segoe UI Semibold", 10f, Dark);
        Put(this, Info.Copyright, 78, 398, 450, 20, "Segoe UI", 8.5f, Grey);

        AcceptButton = ok;
        CancelButton = cancel;
        ActiveControl = ok;
        cancel.Click += (s, e) => Close();
        if (updating > 0) Shown += (s, e) => ok.PerformClick();
        ok.Click += (s, e) =>
        {
            if (Done) { Program.OpenDefaults(); Close(); return; }
            working = true;
            ok.Enabled = cancel.Enabled = icon.Visible = false;
            bar.Visible = true;
            bool desk = updating > 0 ? Program.HasDesktopIcon() : icon.Checked;
            var t = new Thread(() =>
            {
                Exception error = null;
                try { if (updating > 0) Program.WaitFor(updating); Program.Install(dir, desk, p => BeginInvoke((Action)(() => bar.Value = p))); }
                catch (Exception x) { error = x; }
                BeginInvoke((Action)(() =>
                {
                    if (error == null && updating > 0) { working = false; Done = true; Program.OpenApp(dir); Close(); }
                    else Finish(error);
                }));
            });
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
        };
        FormClosing += (s, e) => e.Cancel = working;
    }

    void Finish(Exception error)
    {
        working = false;
        bar.Visible = false;
        ok.Enabled = cancel.Enabled = true;
        if (error != null)
        {
            icon.Visible = true;
            ok.Text = "Try again";
            MessageBox.Show(this, error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }
        Done = true;
        title.Text = update ? "PDF Desk is up to date" : "PDF Desk is installed";
        text.Text = "Start it from the Start menu" + (icon.Checked ? " or the desktop" : "") + ".\n\nTo open all your PDFs with it, choose " +
                    "“Set as default”. Windows Settings opens; press “Set default” at the top of the page.";
        ok.Text = "Set as default…";
        cancel.Text = "Close";
    }
}
#endif
