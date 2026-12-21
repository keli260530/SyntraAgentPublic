// Syntra 星樞 一鍵安裝程式（Install_Syntra.exe）
// 對應 Install_Syntra.bat 的原生執行檔版本，放在原始碼專案根目錄雙擊即可安裝並啟動。
// 註：需以 .NET Framework 4 內建 csc（C# 5）編譯，禁用 C# 6+ 語法。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using Microsoft.Win32;

[assembly: AssemblyTitle("Syntra 星樞 一鍵安裝程式")]
[assembly: AssemblyProduct("Syntra Agent")]
[assembly: AssemblyDescription("Syntra Agent 一鍵環境安裝與啟動引導 (MIT License)")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class SyntraOneClickInstall
{
    private const string UninstallRegPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Syntra.Source";
    private const string PythonMarker = ".syntra_installed_python";

    private static int Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; } catch { }
        try { Console.Title = "Syntra Agent · 一鍵自動安裝程式 (MIT 開源核心)"; } catch { }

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
        bool checkOnly = false;
        foreach (string a in args)
        {
            if (string.Equals(a, "--check", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(a, "--dry-run", StringComparison.OrdinalIgnoreCase))
            {
                checkOnly = true;
            }
        }

        if (checkOnly)
        {
            return RunCheck(root);
        }

        Console.WriteLine("==============================================================");
        Console.WriteLine("  Syntra Agent · 商用級一鍵環境安裝與啟動引導 (MIT License)");
        Console.WriteLine("==============================================================");
        Console.WriteLine();

        // 1. 優先偵測獨立內建執行環境 (runtime\Syntra.exe + Syntra.exe)
        string bundledExe = Path.Combine(root, "Syntra.exe");
        string bundledRuntimeExe = Path.Combine(root, "runtime", "Syntra.exe");
        if (File.Exists(bundledRuntimeExe) && File.Exists(bundledExe))
        {
            Console.WriteLine("[偵測完成] 已具備內建獨立執行環境，正在建立捷徑並啟動 Syntra...");
            string bundledPy = Path.Combine(root, "runtime", "python.exe");
            string shortcutScript = Path.Combine(root, "scripts", "setup_startup_and_shortcut.py");
            if (File.Exists(bundledPy) && File.Exists(shortcutScript))
            {
                RunProcess(bundledPy, "\"" + shortcutScript + "\" --silent --no-autostart", root, true, true);
            }
            StartDetached(bundledExe, "", root, false);
            return 0;
        }

        // 2. 動態偵測本機 Python 3.9+
        string[] py = FindPython();
        if (py == null)
        {
            Console.WriteLine("[1/4] 本機尚未安裝 Python 3.9+，嘗試透過 Windows winget 自動安裝 Python 3.11...");
            if (HasCommandOnPath("winget.exe"))
            {
                int wrc = RunProcess("winget",
                    "install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements",
                    root, false, false);
                if (wrc == 0)
                {
                    RefreshUserPath();
                    py = FindPython();
                    if (py != null)
                    {
                        try { File.WriteAllText(Path.Combine(root, PythonMarker), "Python.Python.3.11\r\n", Encoding.ASCII); }
                        catch { }
                    }
                }
            }
        }

        if (py == null)
        {
            Console.WriteLine();
            Console.WriteLine("[錯誤] 找不到 Python 3.9 以上版本，且無法自動安裝。");
            Console.WriteLine("請先至 https://www.python.org/downloads/ 下載安裝 Python 3.11+（安裝時請勾選 Add Python to PATH），");
            Console.WriteLine("裝完後再次雙擊本檔案即可一鍵完成。");
            return 2;
        }

        Console.WriteLine("[1/4] 偵測到 Python：" + FormatCmd(py));

        // 3. 建立專案隔離虛擬環境 .venv
        string venvDir = Path.Combine(root, ".venv");
        string venvPy = Path.Combine(venvDir, "Scripts", "python.exe");
        string venvPyw = Path.Combine(venvDir, "Scripts", "pythonw.exe");
        if (!File.Exists(venvPy))
        {
            Console.WriteLine("[2/4] 正在建立獨立隔離環境 (.venv)...");
            string venvArgs = JoinPrefix(py, "-m venv \"" + venvDir + "\"");
            if (RunProcess(py[0], venvArgs, root, false, false) != 0 || !File.Exists(venvPy))
            {
                Console.WriteLine("[錯誤] 建立虛擬環境失敗，請確認磁碟空間與目錄寫入權限。");
                return 3;
            }
        }
        else
        {
            Console.WriteLine("[2/4] 已偵測到獨立環境 (.venv)，跳過重建。");
        }

        // 4. 依本機硬體環境自適應安裝相依套件
        Console.WriteLine("[3/4] 正在依您的電腦環境自動安裝必要相依套件（首次可能需要 1~3 分鐘）...");
        RunProcess(venvPy, "-m pip install --upgrade pip --quiet", root, true, true);
        string reqPath = Path.Combine(root, "requirements.txt");
        int instRc = RunProcess(venvPy, "-m installer --recommended --yes", root, false, false);
        if (instRc != 0)
        {
            Console.WriteLine("[提示] 切換至標準 requirements.txt 安裝模式...");
            if (RunProcess(venvPy, "-m pip install -r \"" + reqPath + "\"", root, false, false) != 0)
            {
                Console.WriteLine("[錯誤] 套件安裝失敗，請檢查網路連線後重試。");
                return 4;
            }
        }
        else if (File.Exists(reqPath))
        {
            RunProcess(venvPy, "-m pip install -r \"" + reqPath + "\" --quiet", root, false, false);
        }

        // 5. 建立桌面單一捷徑與開始功能表圖示
        Console.WriteLine("[4/4] 正在建立桌面單一捷徑與開始功能表圖示...");
        string setupShortcut = Path.Combine(root, "scripts", "setup_startup_and_shortcut.py");
        if (File.Exists(setupShortcut))
        {
            RunProcess(venvPy, "\"" + setupShortcut + "\" --no-autostart", root, true, true);
        }

        // 6. 註冊至 Windows「設定 → 應用程式」
        RegisterUninstallEntry(root);

        Console.WriteLine();
        Console.WriteLine("==============================================================");
        Console.WriteLine("  安裝完成！桌面已建立單一「Syntra」捷徑，正在啟動 Syntra...");
        Console.WriteLine("  日後要移除：Windows「設定 → 應用程式」或雙擊 Uninstall_Syntra.exe");
        Console.WriteLine("==============================================================");

        string appScript = Path.Combine(root, "desktop_app.py");
        string launchExe = File.Exists(venvPyw) ? venvPyw : venvPy;
        StartDetached(launchExe, "\"" + appScript + "\"", root, true);
        return 0;
    }

    private static int RunCheck(string root)
    {
        string[] required = new[]
        {
            "desktop_app.py",
            "requirements.txt",
            Path.Combine("installer", "__main__.py")
        };
        var missing = new List<string>();
        foreach (string rel in required)
        {
            if (!File.Exists(Path.Combine(root, rel))) missing.Add(rel);
        }
        if (missing.Count > 0)
        {
            Console.WriteLine("CHECK_FAIL missing: " + string.Join(", ", missing.ToArray()));
            return 2;
        }

        string[] py = FindPython();
        if (py == null)
        {
            Console.WriteLine("CHECK_FAIL python: not found (>= 3.9 required)");
            return 2;
        }

        Console.WriteLine("CHECK_OK");
        Console.WriteLine("root=" + root);
        Console.WriteLine("python=" + FormatCmd(py));
        return 0;
    }

    private static void RegisterUninstallEntry(string root)
    {
        try
        {
            string uninstExe = Path.Combine(root, "Uninstall_Syntra.exe");
            string uninstBat = Path.Combine(root, "Uninstall_Syntra.bat");
            string uninstTarget = File.Exists(uninstExe) ? uninstExe : uninstBat;
            string iconPath = Path.Combine(root, "assets", "syntra_icon.ico");

            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallRegPath))
            {
                if (key == null) return;
                key.SetValue("DisplayName", "Syntra Agent（一鍵安裝版）", RegistryValueKind.String);
                key.SetValue("Publisher", "Syntra Contributors (MIT)", RegistryValueKind.String);
                key.SetValue("InstallLocation", root, RegistryValueKind.String);
                if (File.Exists(iconPath))
                    key.SetValue("DisplayIcon", iconPath, RegistryValueKind.String);
                key.SetValue("UninstallString", "\"" + uninstTarget + "\"", RegistryValueKind.String);
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }
        catch { }
    }

    private static string[] FindPython()
    {
        string custom = Environment.GetEnvironmentVariable("SYNTRA_PYTHON");
        if (!string.IsNullOrEmpty(custom) && File.Exists(custom) && ProbePython(custom, ""))
            return new[] { custom };

        foreach (string cmd in new[] { "python.exe", "python3.exe" })
        {
            string found = FindExeOnPath(cmd);
            if (!string.IsNullOrEmpty(found) && ProbePython(found, ""))
                return new[] { found };
        }

        string pyLauncher = FindExeOnPath("py.exe");
        if (!string.IsNullOrEmpty(pyLauncher) && ProbePython(pyLauncher, "-3"))
            return new[] { pyLauncher, "-3" };

        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string fromLocal = FindHighestPythonExe(Path.Combine(localAppData, "Programs", "Python"));
        if (!string.IsNullOrEmpty(fromLocal))
            return new[] { fromLocal };

        string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string fromPf = FindHighestPythonExe(programFiles);
        if (!string.IsNullOrEmpty(fromPf))
            return new[] { fromPf };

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

    private static bool HasCommandOnPath(string exeName)
    {
        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string raw in pathEnv.Split(';'))
        {
            string dir = raw.Trim().Trim('"');
            if (string.IsNullOrEmpty(dir)) continue;
            try
            {
                if (File.Exists(Path.Combine(dir, exeName))) return true;
            }
            catch { }
        }
        return false;
    }

    private static void RefreshUserPath()
    {
        try
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string p311 = Path.Combine(local, "Programs", "Python", "Python311");
            string s311 = Path.Combine(p311, "Scripts");
            string cur = Environment.GetEnvironmentVariable("PATH") ?? "";
            Environment.SetEnvironmentVariable("PATH", p311 + ";" + s311 + ";" + cur);
        }
        catch { }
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

    private static int RunProcess(string exe, string args, string workDir, bool hideWindow, bool suppressOutput)
    {
        try
        {
            var psi = new ProcessStartInfo(exe, args)
            {
                UseShellExecute = false,
                CreateNoWindow = hideWindow,
                WorkingDirectory = workDir,
                RedirectStandardOutput = suppressOutput,
                RedirectStandardError = suppressOutput
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["LC_ALL"] = "C.UTF-8";
            psi.EnvironmentVariables["LANG"] = "C.UTF-8";
            using (Process p = Process.Start(psi))
            {
                if (p == null) return 1;
                if (suppressOutput)
                {
                    try { p.StandardOutput.ReadToEnd(); } catch { }
                    try { p.StandardError.ReadToEnd(); } catch { }
                }
                p.WaitForExit();
                return p.ExitCode;
            }
        }
        catch
        {
            return 1;
        }
    }

    private static void StartDetached(string exe, string args, string workDir, bool hideWindow)
    {
        try
        {
            var psi = new ProcessStartInfo(exe, args)
            {
                UseShellExecute = false,
                CreateNoWindow = hideWindow,
                WorkingDirectory = workDir
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["LC_ALL"] = "C.UTF-8";
            psi.EnvironmentVariables["LANG"] = "C.UTF-8";
            Process.Start(psi);
        }
        catch (Exception ex)
        {
            Console.WriteLine("[警告] 無法自動啟動：" + ex.Message);
        }
    }

    private static string JoinPrefix(string[] cmd, string rest)
    {
        var sb = new StringBuilder();
        for (int i = 1; i < cmd.Length; i++) sb.Append(cmd[i]).Append(' ');
        sb.Append(rest);
        return sb.ToString();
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
