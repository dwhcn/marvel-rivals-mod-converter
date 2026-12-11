using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Launcher
{
    [STAThread]
    static void Main()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(dir, "runtime");
        try
        {
            var launch = new ProcessStartInfo {
                FileName = Path.Combine(runtime, "pythonw.exe"),
                Arguments = "-X utf8 \"" + Path.Combine(dir, "window.py") + "\"",
                WorkingDirectory = dir,
                UseShellExecute = false
            };
            launch.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, "tcl", "tcl8.6");
            launch.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, "tcl", "tk8.6");
            Process.Start(launch);
        }
        catch (Exception e)
        {
            MessageBox.Show(e.Message, "漫威争锋 Mod 转换工具");
        }
    }
}
