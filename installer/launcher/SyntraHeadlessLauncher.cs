// Syntra 星樞 無介面伺服器啟動器（Start_Syntra_Server.exe）
// 對應 Start_Syntra_Server.bat，啟動 syntra_headless.py serve 並轉發所有參數。
// 註：需以 .NET Framework 4 內建 csc（C# 5）編譯，禁用 C# 6+ 語法。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;

[assembly: AssemblyTitle("Syntra 星樞 無介面伺服器")]
[assembly: AssemblyProduct("Syntra Agent")]
[assembly: AssemblyDescription("Syntra Headless Server Launcher")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class SyntraHeadlessLauncher
{
    private static int Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; } catch { }
        try { Console.Title = "Syntra 星樞 · 無介面伺服器"; } catch { }

        bool doubleClicked = (args == null || args.Length == 0);
        int rc = Run(args ?? new string[0]);
        if (doubleClicked && rc != 0)
        {
            Console.WriteLine();
            Console.Write("按 Enter 關閉視窗...");
            try { Console.ReadLine(); } catch { }
        }
        return rc;
    }

    private static int Run(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string script = Path.Combine(root, "syntra_headless.py");
        if (!File.Exists(script))
        {
            Console.WriteLine("[錯誤] 找不到 syntra_headless.py，請確認本程式位於 Syntra 專案根目錄。");
            return 2;
        }

        bool probeMode = false;
        var forwardArgs = new List<string>();
        foreach (string a in args)
        {
            if (string.Equals(a, "--probe", StringComparison.OrdinalIgnoreCase))
                probeMode = true;
            else
                forwardArgs.Add(a);
        }

        string[] py = FindPython(root);
        if (py == null)
        {
            Console.WriteLine("[錯誤] 找不到 Python 3.9 以上版本。請先執行「Install_Syntra.exe」或安裝 Python 3.11+。");
            return 2;
        }

        if (probeMode)
        {
            Console.WriteLine("PROBE_OK");
            Console.WriteLine("python=" + FormatCmd(py));
            Console.WriteLine("script=" + script);
            return 0;
        }

        var sb = new StringBuilder();
        for (int i = 1; i < py.Length; i++) sb.Append(py[i]).Append(' ');
        sb.Append('"').Append(script).Append("\" serve");
        foreach (string a in forwardArgs) sb.Append(' ').Append(Quote(a));

        var psi = new ProcessStartInfo(py[0], sb.ToString())
        {
            UseShellExecute = false,
            WorkingDirectory = root
        };
        psi.EnvironmentVariables["PYTHONUTF8"] = "1";
        psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        psi.EnvironmentVariables["LC_ALL"] = "C.UTF-8";
        psi.EnvironmentVariables["LANG"] = "C.UTF-8";

        try
        {
            using (Process p = Process.Start(psi))
            {
                if (p == null) return 1;
                p.WaitForExit();
                return p.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine("[錯誤] 無法啟動無介面伺服器：" + ex.Message);
            return 1;
        }
    }

    private static string[] FindPython(string root)
    {
        string venvPy = Path.Combine(root, ".venv", "Scripts", "python.exe");
        if (File.Exists(venvPy)) return new[] { venvPy };

        string runtimePy = Path.Combine(root, "runtime", "python.exe");
        if (File.Exists(runtimePy)) return new[] { runtimePy };

        string custom = Environment.GetEnvironmentVariable("SYNTRA_PYTHON");
        if (!string.IsNullOrEmpty(custom) && File.Exists(custom) && ProbePython(custom, ""))
            return new[] { custom };

        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string fromLocal = FindHighestPythonExe(Path.Combine(localAppData, "Programs", "Python"));
        if (!string.IsNullOrEmpty(fromLocal)) return new[] { fromLocal };

        foreach (string cmd in new[] { "python.exe", "python3.exe" })
        {
            string found = FindExeOnPath(cmd);
            if (!string.IsNullOrEmpty(found) && ProbePython(found, ""))
                return new[] { found };
        }

        string pyLauncher = FindExeOnPath("py.exe");
        if (!string.IsNullOrEmpty(pyLauncher) && ProbePython(pyLauncher, "-3"))
            return new[] { pyLauncher, "-3" };

        string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string fromPf = FindHighestPythonExe(programFiles);
        if (!string.IsNullOrEmpty(fromPf)) return new[] { fromPf };

        return null;
    }

    private static string FindHighestPythonExe(string rootDir)
    {
        if (string.IsNullOrEmpty(rootDir) || !Directory.Exists(rootDir)) return null;
        string best = null;
        int bestVer = -1;
        try
        {
            foreach (string sub in Directory.GetDirectories(rootDir, "Python3*"))
            {
                string exe = Path.Combine(sub, "python.exe");
                if (!File.Exists(exe)) continue;
                int ver = ParsePython3Minor(Path.GetFileName(sub));
                if (ver >= 9 && ver > bestVer && ProbePython(exe, ""))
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

    private static string FindExeOnPath(string exeName)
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

    private static bool ProbePython(string exe, string prefixArgs)
    {
        string args = (string.IsNullOrEmpty(prefixArgs) ? "" : prefixArgs + " ")
            + "-c \"import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)\"";
        try
        {
            var psi = new ProcessStartInfo(exe, args)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            using (Process p = Process.Start(psi))
            {
                if (p == null) return false;
                if (!p.WaitForExit(15000))
                {
                    try { p.Kill(); } catch { }
                    return false;
                }
                return p.ExitCode == 0;
            }
        }
        catch
        {
            return false;
        }
    }

    private static string Quote(string a)
    {
        if (a.Length > 0 && a.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return a;
        return "\"" + a.Replace("\"", "\\\"") + "\"";
    }

    private static string FormatCmd(string[] cmd)
    {
        var sb = new StringBuilder();
        for (int i = 0; i < cmd.Length; i++)
        {
            if (i > 0) sb.Append(' ');
            sb.Append(cmd[i]);
        }
        return sb.ToString();
    }
}
