// Syntra 星樞 無黑窗快速啟動器（Start_Syntra.exe）
// 同時對應 Start_Syntra.bat 與 Start_Syntra_Silent.vbs，無主控台視窗啟動桌面版。
// 註：需以 .NET Framework 4 內建 csc（C# 5）編譯，禁用 C# 6+ 語法。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("Syntra 星樞")]
[assembly: AssemblyProduct("Syntra Agent")]
[assembly: AssemblyDescription("Syntra 星樞 桌面版快速啟動器")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class SyntraQuickLaunch
{
    [STAThread]
    private static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string appScript = Path.Combine(root, "desktop_app.py");

        bool probeMode = false;
        string probeFile = Path.Combine(Path.GetTempPath(), "syntra_quicklaunch_probe.txt");
        var forwardArgs = new List<string>();
        foreach (string a in (args ?? new string[0]))
        {
            if (string.Equals(a, "--probe", StringComparison.OrdinalIgnoreCase))
            {
                probeMode = true;
            }
            else if (a.StartsWith("--probe=", StringComparison.OrdinalIgnoreCase))
            {
                probeMode = true;
                string p = a.Substring("--probe=".Length).Trim().Trim('"');
                if (!string.IsNullOrEmpty(p)) probeFile = p;
            }
            else
            {
                forwardArgs.Add(a);
            }
        }

        string bundledExe = Path.Combine(root, "Syntra.exe");
        string bundledRuntimeExe = Path.Combine(root, "runtime", "Syntra.exe");
        if (File.Exists(bundledExe) && File.Exists(bundledRuntimeExe))
        {
            if (probeMode)
            {
                WriteProbe(probeFile, "bundled", bundledExe, appScript);
                return 0;
            }
            StartSilent(bundledExe, JoinQuoted(forwardArgs), root);
            return 0;
        }

        string pythonw = FindPythonW(root);
        if (string.IsNullOrEmpty(pythonw))
        {
            if (probeMode)
            {
                WriteProbe(probeFile, "missing", "", appScript);
                return 2;
            }
            MessageBox.Show(
                "找不到可用的 Python，無法啟動 Syntra。\n\n請先雙擊「Install_Syntra.exe」完成安裝，再重新開啟。",
                "Syntra 星樞",
                MessageBoxButtons.OK,
                MessageBoxIcon.Exclamation);
            return 1;
        }

        if (probeMode)
        {
            WriteProbe(probeFile, "pythonw", pythonw, appScript);
            return 0;
        }

        if (!File.Exists(appScript))
        {
            MessageBox.Show(
                "找不到 desktop_app.py，請確認本程式位於 Syntra 專案根目錄。",
                "Syntra 星樞",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error);
            return 1;
        }

        string shortcutScript = Path.Combine(root, "scripts", "setup_startup_and_shortcut.py");
        if (File.Exists(shortcutScript))
        {
            try
            {
                var sPsi = new ProcessStartInfo(pythonw, "\"" + shortcutScript + "\" --silent --no-autostart")
                {
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WorkingDirectory = root
                };
                sPsi.EnvironmentVariables["PYTHONUTF8"] = "1";
                sPsi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                sPsi.EnvironmentVariables["LC_ALL"] = "C.UTF-8";
                sPsi.EnvironmentVariables["LANG"] = "C.UTF-8";
                using (Process sp = Process.Start(sPsi))
                {
                    if (sp != null) sp.WaitForExit(3000);
                }
            }
            catch { }
        }

        string launchArgs = "\"" + appScript + "\"";
        string extra = JoinQuoted(forwardArgs);
        if (!string.IsNullOrEmpty(extra)) launchArgs += " " + extra;

        if (!StartSilent(pythonw, launchArgs, root))
        {
            return 1;
        }
        return 0;
    }

    private static string FindPythonW(string root)
    {
        string[] localCandidates = new[]
        {
            Path.Combine(root, ".venv", "Scripts", "pythonw.exe"),
            Path.Combine(root, "runtime", "Syntra.exe"),
            Path.Combine(root, "runtime", "pythonw.exe")
        };
        foreach (string c in localCandidates)
        {
            if (File.Exists(c)) return c;
        }

        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string fromLocal = FindHighestPythonW(Path.Combine(localAppData, "Programs", "Python"));
        if (!string.IsNullOrEmpty(fromLocal)) return fromLocal;

        string fromPath = FindOnPath("pythonw.exe");
        if (!string.IsNullOrEmpty(fromPath)) return fromPath;

        string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string fromPf = FindHighestPythonW(programFiles);
        if (!string.IsNullOrEmpty(fromPf)) return fromPf;

        return null;
    }

    private static string FindHighestPythonW(string rootDir)
    {
        if (string.IsNullOrEmpty(rootDir) || !Directory.Exists(rootDir)) return null;
        string best = null;
        int bestVer = -1;
        try
        {
            foreach (string sub in Directory.GetDirectories(rootDir, "Python3*"))
            {
                string exe = Path.Combine(sub, "pythonw.exe");
                if (!File.Exists(exe)) continue;
                int ver = ParsePython3Minor(Path.GetFileName(sub));
                if (ver >= 9 && ver > bestVer)
                {
                    bestVer = ver;
                    best = exe;
                }
            }
        }
        catch { }
        return best;
    }

    private static int ParsePython3Minor(string folderName)
    {
        if (string.IsNullOrEmpty(folderName)) return -1;
        var digits = new StringBuilder();
        foreach (char ch in folderName)
        {
            if (ch >= '0' && ch <= '9') digits.Append(ch);
        }
        string d = digits.ToString();
        int ver;
        if (d.Length >= 2 && d[0] == '3' && int.TryParse(d.Substring(1), out ver))
            return ver;
        return -1;
    }

    private static string FindOnPath(string exeName)
    {
        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string raw in pathEnv.Split(';'))
        {
            string dir = raw.Trim().Trim('"');
            if (string.IsNullOrEmpty(dir)) continue;
            if (dir.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0) continue;
            try
            {
                string candidate = Path.Combine(dir, exeName);
                if (File.Exists(candidate)) return candidate;
            }
            catch { }
        }
        return null;
    }

    private static void WriteProbe(string probeFile, string mode, string pythonPath, string targetPath)
    {
        try
        {
            string dir = Path.GetDirectoryName(probeFile);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string text = "mode=" + mode + "\r\npython=" + pythonPath + "\r\ntarget=" + targetPath + "\r\n";
            File.WriteAllText(probeFile, text, new UTF8Encoding(false));
        }
        catch { }
    }

    private static bool StartSilent(string exe, string args, string workDir)
    {
        try
        {
            var psi = new ProcessStartInfo(exe, args)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                WorkingDirectory = workDir
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["LC_ALL"] = "C.UTF-8";
            psi.EnvironmentVariables["LANG"] = "C.UTF-8";
            Process.Start(psi);
            return true;
        }
        catch (Exception ex)
        {
            MessageBox.Show("啟動 Syntra 失敗：\n" + exe + "\n" + ex.Message,
                "Syntra 星樞", MessageBoxButtons.OK, MessageBoxIcon.Exclamation);
            return false;
        }
    }

    private static string JoinQuoted(List<string> items)
    {
        var sb = new StringBuilder();
        foreach (string a in items)
        {
            if (sb.Length > 0) sb.Append(' ');
            if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"' }) < 0)
                sb.Append(a);
            else
                sb.Append('"').Append(a.Replace("\"", "\\\"")).Append('"');
        }
        return sb.ToString();
    }
}
