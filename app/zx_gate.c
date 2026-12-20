/* Windows x64. Private helper for runner.py only. No shell, no CRT.
   The parent starts us with:  "<absolute gate path>" <list2cmdline(argv)>
   No child creation until the parent has assigned the Job AND sent G.
   As in 4.6 the job controls lifetime, not filesystem or network access. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static STARTUPINFOW startup;
static PROCESS_INFORMATION proc;

static DWORD failure(DWORD error)
{
    char msg[] = "Windows process launch failed (Win32 0x00000000).\r\n";
    DWORD i, done;
    for (i = 0; i < 8; ++i) {
        msg[sizeof(msg) - 6 - i] = "0123456789ABCDEF"[error & 15];
        error >>= 4;
    }
    WriteFile(startup.hStdError, msg, sizeof(msg)-1, &done, NULL);
    return 1;
}

static DWORD run_gate(void)
{
    DWORD n, rc;
    BYTE permission = 0;
    BOOL in_job = FALSE;
    LPWSTR command;
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    startup.hStdError = GetStdHandle(STD_ERROR_HANDLE);

    /* Never let a buffered reader consume any bytes of the test input. */
    if (!ReadFile(startup.hStdInput, &permission, 1, &n, NULL) ||
        n != 1 || permission != 'G') return 2;
    if (!IsProcessInJob(GetCurrentProcess(), NULL, &in_job))
        return failure(GetLastError());
    if (!in_job) return failure(ERROR_ACCESS_DENIED);

    /* A Windows file name cannot contain a double quote. Skip only our
       own quoted path. Pass the remainder unchanged to CreateProcessW. */
    command = GetCommandLineW();
    if (!command || *command++ != L'"') return 2;
    while (*command && *command != L'"') ++command;
    if (*command++ != L'"' || *command++ != L' ' || !*command) return 2;

    if (!SetHandleInformation(startup.hStdInput, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) ||
        !SetHandleInformation(startup.hStdOutput, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) ||
        !SetHandleInformation(startup.hStdError, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT))
        return failure(GetLastError());

    if (!CreateProcessW(NULL, command, NULL, NULL, TRUE, CREATE_NO_WINDOW,
                        NULL, NULL, &startup, &proc)) return failure(GetLastError());
    CloseHandle(proc.hThread);
    if (WaitForSingleObject(proc.hProcess, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(proc.hProcess, &rc)) {
        DWORD err = GetLastError();
        CloseHandle(proc.hProcess);
        return failure(err);
    }
    CloseHandle(proc.hProcess);
    /* Match runner.py --gate, including Windows exception exit codes. */
    return rc < 256 ? rc : 1;
}

void mainCRTStartup(void)
{
    ExitProcess(run_gate());
}
