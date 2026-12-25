// JARVIS.exe: a real program for Windows to pin, search for and show in the taskbar. It only starts
// jarvis_app.py with the project's own Python, so changing his code never means rebuilding this.
//   JARVIS.exe             open him
//   JARVIS.exe --install   add him to the Start menu and the Desktop
//   JARVIS.exe --uninstall remove those again
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("JARVIS")]
[assembly: AssemblyProduct("JARVIS")]
[assembly: AssemblyVersion("1.0.0.0")]

static class JarvisLauncher
{
    const string AppId = "JARVIS.Assistant";      // the same as APP_ID in jarvis_app.py

    [STAThread]
    static int Main(string[] args)
    {
        string exe = Assembly.GetExecutingAssembly().Location, root = Path.GetDirectoryName(exe);
        string mode = args.Length > 0 ? args[0] : "";
        if (mode == "--install" || mode == "--uninstall")
        {
            // People search for him by name. An id of its own, or Windows takes the two for one and lists only the first
            string alfred = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Alfred.lnk");
            if (mode == "--install") Shortcut(alfred, exe, root, "JARVIS.Alfred", "Alfred, your butler");
            else if (File.Exists(alfred)) File.Delete(alfred);
            foreach (var folder in new[] { Environment.SpecialFolder.Programs, Environment.SpecialFolder.DesktopDirectory })
            {
                string link = Path.Combine(Environment.GetFolderPath(folder), "JARVIS.lnk");
                if (mode == "--install") Shortcut(link, exe, root, AppId, "JARVIS, your assistant");
                else if (File.Exists(link)) File.Delete(link);
            }
            return 0;
        }

        string python = Path.Combine(root, @"venv\Scripts\pythonw.exe"), script = Path.Combine(root, "jarvis_app.py");
        if (!File.Exists(python) || !File.Exists(script))
            return Fail("JARVIS.exe has to stay in his project folder, next to jarvis_app.py and venv.\n\nLooked in: " + root);
        try
        {
            var process = Process.Start(new ProcessStartInfo(python, "\"" + script + "\"") { WorkingDirectory = root, UseShellExecute = false });
            // Long enough to notice that he can't start at all; after that he has a window to say so himself
            if (process.WaitForExit(4000) && process.ExitCode != 0)
                return Fail("JARVIS couldn't start. The reason is at the end of:\n\n" + Path.Combine(root, @"logs\app.log"));
        }
        catch (Exception e) { return Fail("JARVIS couldn't start: " + e.Message); }
        return 0;
    }

    static int Fail(string text)
    {
        MessageBox.Show(text, "JARVIS", MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 1;
    }

    // The shortcut carries the same app id as the window, so pinning and grouping on the taskbar work
    static void Shortcut(string path, string exe, string root, string id, string description)
    {
        var link = (IShellLinkW)new ShellLink();
        link.SetPath(exe);
        link.SetWorkingDirectory(root);
        link.SetDescription(description);
        link.SetIconLocation(exe, 0);
        var store = (IPropertyStore)link;
        var key = new PropertyKey { Format = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = 5 };
        var value = new PropVariant { Type = 31, Pointer = Marshal.StringToCoTaskMemUni(id) };
        store.SetValue(ref key, ref value);
        store.Commit();
        Marshal.FreeCoTaskMem(value.Pointer);
        ((IPersistFile)link).Save(path, true);
    }

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class ShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int size, IntPtr data, uint flags);
        void GetIDList(out IntPtr list);
        void SetIDList(IntPtr list);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int size);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder folder, int size);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string folder);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder arguments, int size);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string arguments);
        void GetHotkey(out short key);
        void SetHotkey(short key);
        void GetShowCmd(out int show);
        void SetShowCmd(int show);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int size, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr window, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid Format; public uint Id; }

    [StructLayout(LayoutKind.Sequential)]
    struct PropVariant { public ushort Type, R1, R2, R3; public IntPtr Pointer, Pointer2; }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }
}
