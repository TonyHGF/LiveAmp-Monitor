using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using System.Reflection;

[assembly: AssemblyTitle("LiveAmp Monitor")]
[assembly: AssemblyDescription("Start the portable EEG monitor for Windows x64")]

static class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(root, "runtime");
        string folder = Path.Combine(root, "app");
        string python = Path.Combine(runtime, "pythonw.exe");
        bool check = args.Length == 1 && args[0] == "--self-test";
        string mode = check ? " --self-test" : (args.Length == 1 && args[0] == "--demo" ? " --demo" : "");
        try
        {
            if (!File.Exists(python) || !File.Exists(Path.Combine(folder, "main.py")))
                throw new FileNotFoundException("Extract the complete ZIP first. Keep app and runtime beside LiveAmp-Monitor.exe.");
            var start = new ProcessStartInfo(python, "-I -B -X utf8 main.py" + mode);
            start.WorkingDirectory = folder;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            var env = start.EnvironmentVariables;
            foreach (var key in new string[] {
                "PYTHONHOME", "PYTHONPATH", "PYLSL_LIB", "QT_PLUGIN_PATH",
                "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_PLATFORM", "QT_QPA_PLATFORMTHEME",
                "QT_STYLE_OVERRIDE", "QML2_IMPORT_PATH", "QT_API"
            })
                env.Remove(key);
            env["PATH"] = runtime + ";" + Environment.SystemDirectory + ";" +
                Environment.GetFolderPath(Environment.SpecialFolder.Windows);
            env["PYQTGRAPH_QT_LIB"] = "PySide6";
            if (check) env["QT_QPA_PLATFORM"] = "offscreen";
            using (var process = Process.Start(start))
            {
                process.WaitForExit();
                if (!check && process.ExitCode != 0 && process.ExitCode != 1)
                    MessageBox.Show("Monitor stopped (exit " + process.ExitCode +
                        "). Extract the ZIP again and check the logs in %LOCALAPPDATA%\\LiveAmp-Monitor.",
                        "LiveAmp Monitor", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return process.ExitCode;
            }
        }
        catch (Exception ex)
        {
            if (!check) MessageBox.Show(ex.Message, "LiveAmp Monitor", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
