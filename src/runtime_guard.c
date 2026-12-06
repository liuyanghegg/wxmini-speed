#define WIN32_LEAN_AND_MEAN
#include <windows.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR command_line, int show)
{
    (void)instance;
    (void)previous;
    (void)command_line;
    (void)show;

    WCHAR module[MAX_PATH];
    if (!GetModuleFileNameW(NULL, module, MAX_PATH))
        return 10;

    WCHAR *slash = module;
    WCHAR *cursor = module;
    while (*cursor) {
        if (*cursor == L'\\' || *cursor == L'/')
            slash = cursor;
        cursor++;
    }
    *slash = 0;

    WCHAR python[MAX_PATH];
    wcscpy_s(python, MAX_PATH, L"C:\\Users\\Administrator\\AppData\\Local\\Programs\\Python\\Python312\\python.exe");

    WCHAR core[MAX_PATH];
    wcscpy_s(core, MAX_PATH, module);
    wcscat_s(core, MAX_PATH, L"\\speed_core.py");

    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES)
        return 11;
    if (GetFileAttributesW(core) == INVALID_FILE_ATTRIBUTES)
        return 12;

    STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    ZeroMemory(&startup, sizeof(startup));
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESHOWWINDOW;
    startup.wShowWindow = SW_HIDE;
    ZeroMemory(&process, sizeof(process));

    WCHAR command[MAX_PATH * 2];
    wcscpy_s(command, MAX_PATH * 2, L"\"");
    wcscat_s(command, MAX_PATH * 2, python);
    wcscat_s(command, MAX_PATH * 2, L"\" \"");
    wcscat_s(command, MAX_PATH * 2, core);
    wcscat_s(command, MAX_PATH * 2, L"\" --speed 10");

    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, module, &startup, &process))
        return 13;

    CloseHandle(process.hThread);
    WaitForSingleObject(process.hProcess, 120000);
    CloseHandle(process.hProcess);
    return 0;
}
