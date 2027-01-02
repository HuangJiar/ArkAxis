// Build with the Windows .NET Framework compiler, without a separate .NET install.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("方舟助手")]
[assembly: AssemblyProduct("ArkDot 方舟助手")]
[assembly: AssemblyDescription("方舟助手 Windows 桌面启动器")]
[assembly: AssemblyCompany("HuangJiar")]
[assembly: AssemblyVersion("@VERSION@.0")]
[assembly: AssemblyFileVersion("@VERSION@.0")]
[assembly: AssemblyInformationalVersion("@VERSION@")]

internal static class Launcher
{
    private const string Title = "方舟助手";
    private const string MutexName = @"Local\ArkDot.Desktop.Bundle.642D9171";

    [STAThread]
    private static int Main()
    {
        // Keep the mutex alive for the entire GUI session so setup can request a clean exit.
        using (var session = new Mutex(false, MutexName))
        {
            try
            {
                string root = AppDomain.CurrentDomain.BaseDirectory;
                string app = Path.Combine(root, "app");
                string runtime = Path.Combine(root, "runtime");
                string python = Path.Combine(runtime, "pythonw.exe");
                string script = Path.Combine(app, "main.py");
                if (!File.Exists(python) || !File.Exists(script) ||
                    !File.Exists(Path.Combine(app, "distribution.json")))
                {
                    throw new FileNotFoundException("程序文件不完整。请完整解压 ZIP 或重新运行安装程序。");
                }

                // No shell, executable search, user-provided scripts or interpolated command lines.
                var start = new ProcessStartInfo {
                    FileName = python,
                    Arguments = "-I -B -X utf8 \"" + script + "\" --elevated-child",
                    WorkingDirectory = app,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                foreach (string key in new [] {
                    "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "VIRTUAL_ENV",
                    "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH",
                    "QML_IMPORT_PATH", "QT_QPA_PLATFORM", "TCL_LIBRARY", "TK_LIBRARY", "MAAFW_BINARY_PATH"
                })
                {
                    start.EnvironmentVariables.Remove(key);
                }
                using (var child = Process.Start(start))
                {
                    child.WaitForExit();
                    return child.ExitCode;
                }
            }
            catch (Exception error)
            {
                MessageBox.Show(error.Message, Title + "启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
