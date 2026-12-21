/*
 * SyntraRescue.exe — Windows 修復畫面（WinRE）／救援隨身碟裡的啟動器。
 *
 * 修復環境沒有 Python，所以這裡只做一件事：找到救援工具，再交給它。
 *   1. 先找救援隨身碟上的  <磁碟>:\SyntraRescue\app\py\python.exe
 *   2. 再找電腦硬碟上的    <磁碟>:\ProgramData\Syntra\Rescue\app\py\python.exe
 *   3. 都找不到：多半是 BitLocker 鎖住，請使用者輸入修復金鑰，用 manage-bde 解鎖後再找一次。
 * 跳過 X:（修復環境自己的虛擬磁碟）。
 *
 * 只用 kernel32（不依賴 C 執行階段），修復環境一定跑得動。
 * 編譯（開發者）：gcc -O2 -s -nostdlib -municode -e entry -o SyntraRescue.exe launcher.c -lkernel32
 */
#include <windows.h>

static size_t wlen(const wchar_t *s) { size_t n = 0; while (s[n]) n++; return n; }

/* out = a + b + c（任一可為 NULL）*/
static void cat3(wchar_t *out, const wchar_t *a, const wchar_t *b, const wchar_t *c) {
    out[0] = 0;
    if (a) lstrcatW(out, a);
    if (b) lstrcatW(out, b);
    if (c) lstrcatW(out, c);
}

static void say(const wchar_t *s) {
    DWORD n;
    HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE);
    WriteConsoleW(h, s, (DWORD)wlen(s), &n, NULL);
}

static int find_tool(const wchar_t *rel_py, const wchar_t *rel_tool, wchar_t *py, wchar_t *tool) {
    for (wchar_t c = L'C'; c <= L'Z'; c++) {
        if (c == L'X') continue;
        wchar_t d[3] = {c, L':', 0};
        cat3(py, d, rel_py, NULL);
        cat3(tool, d, rel_tool, NULL);
        if (GetFileAttributesW(py) != INVALID_FILE_ATTRIBUTES &&
            GetFileAttributesW(tool) != INVALID_FILE_ATTRIBUTES)
            return 1;
    }
    return 0;
}

static int locate(wchar_t *py, wchar_t *tool) {
    if (find_tool(L"\\SyntraRescue\\app\\py\\python.exe", L"\\SyntraRescue\\app\\rescue_tool.py", py, tool))
        return 1;
    return find_tool(L"\\ProgramData\\Syntra\\Rescue\\app\\py\\python.exe",
                     L"\\ProgramData\\Syntra\\Rescue\\app\\rescue_tool.py", py, tool);
}

static DWORD run_wait(wchar_t *cmdline) {
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    DWORD code = 1;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    if (!CreateProcessW(NULL, cmdline, NULL, NULL, FALSE, 0, NULL, NULL, &si, &pi))
        return (DWORD)-1;
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return code;
}

static void try_unlock(void) {
    wchar_t key[128];
    DWORD n = 0;
    say(L"\r\n  找不到 Syntra 救援工具。電腦硬碟可能被 BitLocker 鎖住了。\r\n"
        L"  Syntra rescue tool not found. The disk may be BitLocker-locked.\r\n\r\n"
        L"  用手機打開 aka.ms/myrecoverykey 登入 Microsoft 帳戶，可以看到 48 位數的修復金鑰。\r\n"
        L"  Get your 48-digit recovery key at aka.ms/myrecoverykey\r\n\r\n"
        L"  輸入修復金鑰後按 Enter（直接按 Enter 離開）/ Recovery key (Enter to exit): ");
    if (!ReadConsoleW(GetStdHandle(STD_INPUT_HANDLE), key, 120, &n, NULL) || n < 3) return;
    while (n > 0 && (key[n - 1] == L'\r' || key[n - 1] == L'\n' || key[n - 1] == L' ')) n--;
    key[n] = 0;
    for (DWORD i = 0; i < n; i++) {           /* 只接受數字和 -，避免奇怪的字元進命令列 */
        if (!((key[i] >= L'0' && key[i] <= L'9') || key[i] == L'-')) {
            say(L"\r\n  金鑰只會有數字和 -。/ Digits and '-' only.\r\n");
            return;
        }
    }
    for (wchar_t c = L'C'; c <= L'Z'; c++) {
        wchar_t cmd[400];
        if (c == L'X') continue;
        wchar_t d[4] = {c, L':', L' ', 0};
        cat3(cmd, L"manage-bde.exe -unlock ", d, L"-RecoveryPassword ");
        lstrcatW(cmd, key);
        run_wait(cmd);
    }
}

static int real_main(void) {
    wchar_t py[MAX_PATH], tool[MAX_PATH], cmd[3 * MAX_PATH];
    SetConsoleOutputCP(65001);
    SetConsoleTitleW(L"Syntra Rescue");
    for (int attempt = 0; attempt < 3; attempt++) {
        if (locate(py, tool)) {
            cat3(cmd, L"\"", py, L"\" -I -B \"");
            lstrcatW(cmd, tool);
            lstrcatW(cmd, L"\"");
            DWORD rc = run_wait(cmd);
            if (rc == (DWORD)-1) {
                say(L"\r\n  救援工具啟動失敗。/ Failed to start the rescue tool.\r\n");
                Sleep(4000);
                return 1;
            }
            return (int)rc;
        }
        try_unlock();
    }
    say(L"\r\n  還是找不到。請回到修復選單使用「系統還原」或「啟動修復」。\r\n"
        L"  Still not found. Use System Restore or Startup Repair.\r\n");
    Sleep(6000);
    return 1;
}

void entry(void) {
    ExitProcess((UINT)real_main());
}
