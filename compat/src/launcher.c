/* 語言啟動檔：複製成 <任意名稱>_JP.exe / _CHT.exe / _CHS.exe 放在遊戲資料夾。
 * 依自己檔名的後綴設定環境變數 GALTL_LANG（ja / zh-Hant / zh-Hans，其他後綴原樣使用），
 * 再啟動 galtl_locale.ini [launcher] exe= 指定的原版執行檔；命令列參數原樣轉交。
 * 相容元件（winmm.dll）讀到 GALTL_LANG 就把讀檔轉向 lang\<語言>\。
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static const WCHAR *skip_arg0(const WCHAR *c)
{
    if (*c == L'"') {
        for (c++; *c && *c != L'"'; c++) {}
        if (*c) c++;
    } else {
        while (*c && *c != L' ' && *c != L'\t') c++;
    }
    while (*c == L' ' || *c == L'\t') c++;
    return c;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, LPWSTR cmd, int show)
{
    WCHAR self[MAX_PATH], dir[MAX_PATH], ini[MAX_PATH], exe[MAX_PATH], target[MAX_PATH];
    WCHAR line[32768], lang[64];
    WCHAR *name, *us, *dot;
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    int n;
    (void)inst; (void)prev; (void)cmd; (void)show;

    n = GetModuleFileNameW(NULL, self, MAX_PATH);
    lstrcpyW(dir, self);
    while (n > 0 && dir[n - 1] != L'\\') n--;
    dir[n] = 0;
    name = self + n;

    dot = name + lstrlenW(name);
    while (dot > name && *dot != L'.') dot--;
    us = dot;
    while (us > name && *us != L'_') us--;
    lang[0] = 0;
    if (*us == L'_' && dot - us - 1 > 0 && dot - us - 1 < 64) {
        lstrcpynW(lang, us + 1, (int)(dot - us));
        if (!lstrcmpiW(lang, L"JP") || !lstrcmpiW(lang, L"JA")) lstrcpyW(lang, L"ja");
        else if (!lstrcmpiW(lang, L"CHT") || !lstrcmpiW(lang, L"TC")) lstrcpyW(lang, L"zh-Hant");
        else if (!lstrcmpiW(lang, L"CHS") || !lstrcmpiW(lang, L"SC")) lstrcpyW(lang, L"zh-Hans");
    }
    SetEnvironmentVariableW(L"GALTL_LANG", lang);  /* 空字串也設：表示不轉向 */

    wsprintfW(ini, L"%sgaltl_locale.ini", dir);
    if (!GetPrivateProfileStringW(L"launcher", L"exe", L"", exe, MAX_PATH, ini)) {
        MessageBoxW(NULL, L"galtl_locale.ini \x7f3a\x5c11 [launcher] exe=", L"galtl", MB_ICONERROR);
        return 1;
    }
    wsprintfW(target, L"%s%s", dir, exe);
    wsprintfW(line, L"\"%s\" ", target);
    lstrcpynW(line + lstrlenW(line), skip_arg0(GetCommandLineW()), 32768 - lstrlenW(line));

    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    if (!CreateProcessW(target, line, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, target, L"galtl: CreateProcess failed", MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
