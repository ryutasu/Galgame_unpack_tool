/* 相容元件的自製 ANSI 測試程式：模仿老遊戲，全部用 A 系列函式與 Shift-JIS 位元組。
 * 在英文語系（cp1252）Windows 上，旁邊放了 winmm.dll 代理時每項都要過；
 * 沒放時 GetACP 等項目必定失敗（CI 也會檢查這點，證明是元件在起作用）。
 * 執行前 run_test.py 會備好 galtl_locale.ini、lang\zh-Hant\、fonts\ 與借字表。
 * 結束碼 = 失敗項數。
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>
#include <stdio.h>
#include <winver.h>
#include <string.h>

#define SJIS_TEST "\x83\x65\x83\x58\x83\x67"                       /* テスト */
#define SJIS_A "\x82\xa0"                                          /* あ */
#define SJIS_GOTHIC "\x82\x6c\x82\x72\x20\x83\x53\x83\x56\x83\x62\x83\x4e" /* ＭＳ ゴシック（半形空白） */
#define SJIS_BORROWED "\x88\x9f"                                   /* 亜：借用字 */
#define W_REAL L"\x4eec"                                           /* 们：真正的字（CP932 沒有） */
#define W_BORROWED L"\x4e9c"

static int failures;

static void check(int ok, const char *what)
{
    printf("%s %s\n", ok ? "PASS" : "FAIL", what);
    if (!ok) failures++;
}

static int read_file_a(const char *name, char *out, int cap)
{
    DWORD got = 0;
    HANDLE h = CreateFileA(name, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return -1;
    ReadFile(h, out, cap - 1, &got, NULL);
    out[got] = 0;
    CloseHandle(h);
    return (int)got;
}

/* 用目前選入的字型把一段文字畫進 64x64 圖，回傳像素指標。wide：0=TextOutA、1=ExtTextOutW、2=TextOutW、3=ExtTextOutA */
static void *render(HDC dc, HBITMAP *bmp, int wide, const void *s, int n)
{
    BITMAPINFO bi;
    void *bits;
    ZeroMemory(&bi, sizeof bi);
    bi.bmiHeader.biSize = sizeof bi.bmiHeader;
    bi.bmiHeader.biWidth = 64;
    bi.bmiHeader.biHeight = -64;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    *bmp = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, &bits, NULL, 0);
    SelectObject(dc, *bmp);
    PatBlt(dc, 0, 0, 64, 64, WHITENESS);
    if (wide == 3) ExtTextOutA(dc, 4, 4, 0, NULL, (LPCSTR)s, n, NULL);
    else if (wide == 2) TextOutW(dc, 4, 4, (LPCWSTR)s, n);
    else if (wide) ExtTextOutW(dc, 4, 4, 0, NULL, (LPCWSTR)s, n, NULL);  /* 沒被接管：當參考答案 */
    else TextOutA(dc, 4, 4, (LPCSTR)s, n);
    GdiFlush();
    return bits;
}

static int enum_found;
static int CALLBACK on_font(const LOGFONTA *lf, const TEXTMETRICA *tm, DWORD type, LPARAM lp)
{
    (void)tm; (void)type; (void)lp;
    if (!strcmp(lf->lfFaceName, SJIS_GOTHIC)) enum_found = 1;
    return 1;
}

/* QLIE 模式（run_test.py --qlie）：元件以 version.dll 載入，ini 關掉碼頁與語系接管、路徑照系統 ACP。
 * Delphi RTL 依 ACP 切路徑，所以 GetACP 要維持系統值，路徑要用 ACP 解讀；字型與畫字仍照 932。 */
static int qlie_main(void)
{
    char buf[MAX_PATH * 2];
    WCHAR wbuf[64];
    HANDLE h;
    HDC dc;
    HFONT font;
    HBITMAP b1, b2;
    void *p1, *p2;
    DWORD dummy;
    check(GetFileVersionInfoSizeA("kernel32.dll", &dummy) > 0, "version.dll forwarding (GetFileVersionInfoSizeA)");
    check(GetACP() != 932, "GetACP left to the system (skip=)");
    check(PRIMARYLANGID(GetUserDefaultLangID()) != LANG_JAPANESE, "GetUserDefaultLangID left to the system");
    GetModuleFileNameA(NULL, buf, sizeof buf);
    h = CreateFileA(buf, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    check(h != INVALID_HANDLE_VALUE, "GetModuleFileNameA path reopens (ACP or 8.3)");
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    check(read_file_a("caf\xe9.txt", buf, sizeof buf) > 0 && !strcmp(buf, "acp"), "path_codepage=0 reads ACP file name");
    check(read_file_a("GameData\\data5.pack", buf, sizeof buf) > 0 && !strcmp(buf, "zh"),
          "redirect GameData\\data5.pack to lang\\zh-Hant");
    check(read_file_a("GameData\\data0.pack", buf, sizeof buf) > 0 && !strcmp(buf, "ja"), "original pack when lang has none");
    CreateDirectoryA("SaveData", NULL);
    h = CreateFileA("SaveData\\s001.dat", GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    check(GetFileAttributesW(L"SaveData\\zh-Hant\\s001.dat") != INVALID_FILE_ATTRIBUTES, "save written to SaveData\\zh-Hant");

    /* 引擎畫字：SHIFTJIS_CHARSET、日文字型名，逐字 ExtTextOutA */
    dc = CreateCompatibleDC(NULL);
    {
        LOGFONTA lf;
        ZeroMemory(&lf, sizeof lf);
        lf.lfHeight = 48;
        lf.lfCharSet = SHIFTJIS_CHARSET;
        lf.lfQuality = NONANTIALIASED_QUALITY;
        lstrcpyA(lf.lfFaceName, SJIS_GOTHIC);
        font = CreateFontIndirectA(&lf);
    }
    SelectObject(dc, font);
    GetTextFaceW(dc, 64, wbuf);
    check(!lstrcmpW(wbuf, L"Noto Sans CJK TC"), "CreateFontIndirectA SJIS face mapped");
    p1 = render(dc, &b1, 3, SJIS_BORROWED, 2);
    p2 = render(dc, &b2, 1, W_REAL, 1);
    check(!memcmp(p1, p2, 64 * 64 * 4), "ExtTextOutA borrowed char draws real char");
    {
        SIZE a, w;
        GetTextExtentPoint32A(dc, SJIS_BORROWED, 2, &a);
        GetTextExtentPoint32W(dc, W_REAL, 1, &w);
        check(a.cx == w.cx && a.cx > 0, "GetTextExtentPoint32A measures the real char");
    }
    printf("%d failure(s)\n", failures);
    return failures;
}

/* KiriKiri 模式（run_test.py --kirikiri）：元件以 version.dll 載入，codepage=0（一律照系統 ACP），
 * remember_w2a=1、redirect_w=1。模仿 KiriKiri：內部字串是 Unicode，用系統 ACP 轉成 ANSI 後才呼叫 A 版 UI 函式。 */
#define W_TITLE L"\x7e41\x9ad4\x6a19\x984c"                                /* 繁體標題 */
#define W_GOTHIC L"\xff2d\xff33 \x30b4\x30b7\x30c3\x30af"                 /* ＭＳ ゴシック */
static int enum_noto;
static int CALLBACK on_noto(const LOGFONTA *lf, const TEXTMETRICA *tm, DWORD type, LPARAM lp)
{
    (void)tm; (void)type; (void)lp;
    if (!strcmp(lf->lfFaceName, "Noto Sans CJK TC")) enum_noto = 1;
    return 1;
}

static int kirikiri_main(void)
{
    char a[64], q[64], buf[MAX_PATH * 2];
    WCHAR wbuf[64];
    DWORD dummy;
    HWND hw;
    HMENU menu;
    HANDLE h;
    HDC dc;
    HFONT font;
    WIN32_FIND_DATAW fdw;
    check(GetFileVersionInfoSizeA("kernel32.dll", &dummy) > 0, "version.dll forwarding (GetFileVersionInfoSizeA)");
    check(GetACP() != 932, "GetACP left to the system");
    GetModuleFileNameA(NULL, buf, sizeof buf);
    h = CreateFileA(buf, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    check(h != INVALID_HANDLE_VALUE, "GetModuleFileNameA path reopens (ACP or 8.3)");
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);

    /* 引擎把標題轉成系統 ACP：cp1252 轉不出，變成 ???? */
    WideCharToMultiByte(CP_ACP, 0, W_TITLE, -1, a, sizeof a, NULL, NULL);
    hw = CreateWindowExA(0, "STATIC", a, WS_POPUP, 0, 0, 10, 10, NULL, NULL, NULL, NULL);
    InternalGetWindowText(hw, wbuf, 64);
    check(!lstrcmpW(wbuf, W_TITLE), "CreateWindowExA title restored from W->A record");
    SetWindowTextA(hw, "x");
    SetWindowTextA(hw, a);
    InternalGetWindowText(hw, wbuf, 64);
    check(!lstrcmpW(wbuf, W_TITLE), "SetWindowTextA title restored");
    lstrcpyA(q, a);
    q[lstrlenA(q) - 1] = 0;  /* 少一個 ? ：不是同一個字串，不可以換 */
    SetWindowTextA(hw, q);
    InternalGetWindowText(hw, wbuf, 64);
    check(!lstrcmpW(wbuf, L"???"), "only exact byte matches are replaced");
    DestroyWindow(hw);

    menu = CreatePopupMenu();
    {
        MENUITEMINFOA mi;
        ZeroMemory(&mi, sizeof mi);
        mi.cbSize = sizeof mi;
        mi.fMask = MIIM_STRING | MIIM_ID;
        mi.wID = 1;
        mi.dwTypeData = a;
        InsertMenuItemA(menu, 0, TRUE, &mi);
        GetMenuStringW(menu, 1, wbuf, 64, MF_BYCOMMAND);
        check(!lstrcmpW(wbuf, W_TITLE), "InsertMenuItemA item restored");
        mi.fMask = MIIM_STRING;
        mi.dwTypeData = "plain";
        SetMenuItemInfoA(menu, 1, FALSE, &mi);
        GetMenuStringW(menu, 1, wbuf, 64, MF_BYCOMMAND);
        check(!lstrcmpW(wbuf, L"plain"), "SetMenuItemInfoA plain text untouched");
        mi.dwTypeData = a;
        SetMenuItemInfoA(menu, 1, FALSE, &mi);
        GetMenuStringW(menu, 1, wbuf, 64, MF_BYCOMMAND);
        check(!lstrcmpW(wbuf, W_TITLE), "SetMenuItemInfoA item restored");
    }
    InsertMenuA(menu, 1, MF_BYPOSITION | MF_STRING, 2, a);
    GetMenuStringW(menu, 2, wbuf, 64, MF_BYCOMMAND);
    check(!lstrcmpW(wbuf, W_TITLE), "InsertMenuA item restored");
    DestroyMenu(menu);

    /* 字型名：引擎用 ACP 轉日文名稱（轉不出），元件依紀錄還原後再照 [fonts] 換 */
    dc = CreateCompatibleDC(NULL);
    {
        LOGFONTA lf;
        ZeroMemory(&lf, sizeof lf);
        lf.lfHeight = 24;
        lf.lfCharSet = DEFAULT_CHARSET;
        WideCharToMultiByte(CP_ACP, 0, W_GOTHIC, -1, lf.lfFaceName, LF_FACESIZE, NULL, NULL);
        font = CreateFontIndirectA(&lf);
    }
    SelectObject(dc, font);
    GetTextFaceW(dc, 64, wbuf);
    check(!lstrcmpW(wbuf, L"Noto Sans CJK TC"), "CreateFontIndirectA lossy face restored and mapped");
    {
        RECT r1 = {0, 0, 1000, 100}, r2 = {0, 0, 1000, 100};
        DrawTextA(dc, a, -1, &r1, DT_CALCRECT | DT_SINGLELINE);
        DrawTextW(dc, W_TITLE, -1, &r2, DT_CALCRECT | DT_SINGLELINE);
        check(r1.right == r2.right && r1.right > 0, "DrawTextA draws the restored text");
    }
    enum_noto = 0;
    EnumFontsA(dc, "Noto Sans CJK TC", on_noto, 0);
    check(enum_noto, "EnumFontsA lists the private font");

    /* W 版開檔轉向（KiriKiri 以 GetProcAddress 取 CreateFileW 開 patch.xp3） */
    {
        typedef HANDLE(WINAPI * cfw_t)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
        cfw_t cfw = (cfw_t)GetProcAddress(GetModuleHandleA("kernel32.dll"), "CreateFileW");
        DWORD got = 0;
        buf[0] = 0;
        h = cfw(L"patch.xp3", GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
        if (h != INVALID_HANDLE_VALUE) { ReadFile(h, buf, 8, &got, NULL); buf[got] = 0; CloseHandle(h); }
        check(!strcmp(buf, "zh"), "CreateFileW (GetProcAddress) redirects patch.xp3");
    }
    check(GetFileAttributesW(L"only_zh.xp3") != INVALID_FILE_ATTRIBUTES, "GetFileAttributesW sees language file");
    h = FindFirstFileW(L"only_zh.xp3", &fdw);
    check(h != INVALID_HANDLE_VALUE, "FindFirstFileW sees language file");
    if (h != INVALID_HANDLE_VALUE) FindClose(h);
    printf("%d failure(s)\n", failures);
    return failures;
}

/* EnumFontFamiliesA 列全部：記下 SHIFTJIS 項目裡有沒有「ＭＳ ゴシック」、隨附字型，以及有沒有重複的家族 */
static int fam_gothic, fam_noto, fam_dup, fam_n;
static char fam_names[2048][LF_FACESIZE];

static int CALLBACK on_family(const LOGFONTA *lf, const TEXTMETRICA *tm, DWORD type, LPARAM lp)
{
    int i;
    (void)tm; (void)type; (void)lp;
    for (i = 0; i < fam_n; i++)
        if (!strcmp(fam_names[i], lf->lfFaceName)) fam_dup++;
    if (fam_n < 2048) lstrcpynA(fam_names[fam_n++], lf->lfFaceName, LF_FACESIZE);
    if (lf->lfCharSet == SHIFTJIS_CHARSET && !strcmp(lf->lfFaceName, SJIS_GOTHIC)) fam_gothic = 1;
    if (lf->lfCharSet == SHIFTJIS_CHARSET && !strcmp(lf->lfFaceName, "Noto Sans CJK TC")) fam_noto = 1;
    return 1;
}

/* Majiro 設定畫面：列字型塞進下拉選單，選中的名稱再拿回來建字型 */
static void majiro_font_menu(void)
{
    HDC dc = CreateCompatibleDC(NULL);
    HWND dlg, cb;
    WCHAR wbuf[64];
    char abuf[64];
    EnumFontFamiliesA(dc, NULL, on_family, 0);
    check(fam_gothic, "EnumFontFamiliesA reports [fonts] face as SHIFTJIS");
    check(fam_noto, "EnumFontFamiliesA reports the private font as SHIFTJIS");
    check(fam_n > 0 && !fam_dup, "EnumFontFamiliesA lists each family once");
    DeleteDC(dc);
    dlg = CreateWindowExA(0, "STATIC", "", WS_POPUP, 0, 0, 10, 10, NULL, NULL, NULL, NULL);
    cb = CreateWindowExA(0, "COMBOBOX", "", WS_CHILD | CBS_DROPDOWNLIST, 0, 0, 100, 100, dlg, (HMENU)100, NULL, NULL);
    SendMessageA(cb, CB_ADDSTRING, 0, (LPARAM)"Arial");
    SendDlgItemMessageA(dlg, 100, CB_INSERTSTRING, 0, (LPARAM)SJIS_GOTHIC);
    wbuf[0] = 0;
    SendMessageW(cb, CB_GETLBTEXT, 0, (LPARAM)wbuf);
    check(!lstrcmpW(wbuf, W_GOTHIC), "CB_INSERTSTRING SJIS shows Japanese");
    check(SendMessageA(cb, CB_GETLBTEXTLEN, 0, 0) == 13, "CB_GETLBTEXTLEN in SJIS bytes");
    abuf[0] = 0;
    SendMessageA(cb, CB_GETLBTEXT, 0, (LPARAM)abuf);
    check(!strcmp(abuf, SJIS_GOTHIC), "CB_GETLBTEXT returns SJIS bytes");
    check(SendMessageA(cb, CB_FINDSTRINGEXACT, (WPARAM)-1, (LPARAM)SJIS_GOTHIC) == 0, "CB_FINDSTRINGEXACT SJIS");
    DestroyWindow(dlg);
}

int main(int argc, char **argv)
{
    char buf[MAX_PATH * 2];
    WCHAR wbuf[64];
    WIN32_FIND_DATAA fd;
    HANDLE h;
    HWND hw;
    HDC dc;
    HFONT font;
    HBITMAP b1, b2, b3;
    void *p1, *p2, *p3;
    int found;

    if (argc > 1 && !strcmp(argv[1], "qlie")) return qlie_main();
    if (argc > 1 && !strcmp(argv[1], "kirikiri")) return kirikiri_main();
#ifdef LOCAL_INJECT  /* 本機用 mingw/wine 驗證時沒有代理轉送，改成直接載入 */
    LoadLibraryA("galtl_locale.dll");
#endif
    check(timeGetTime() != 0, "winmm forwarding (timeGetTime)");
    check(GetACP() == 932, "GetACP == 932");
    check(MultiByteToWideChar(CP_ACP, 0, SJIS_A, 2, wbuf, 64) == 1 && wbuf[0] == 0x3042, "MultiByteToWideChar CP_ACP as 932");
    {
        UINT(WINAPI * p)(void) = (UINT(WINAPI *)(void))GetProcAddress(GetModuleHandleA("kernel32.dll"), "GetACP");
        check(p && p() == 932, "GetProcAddress returns hook");
    }
    check(PRIMARYLANGID(GetUserDefaultLangID()) == LANG_JAPANESE, "GetUserDefaultLangID japanese");

    /* 執行檔路徑本身含日文（CI 放在「ゲーム」資料夾）：取回的 A 路徑要能拿來開檔 */
    GetModuleFileNameA(NULL, buf, sizeof buf);
    h = CreateFileA(buf, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    check(h != INVALID_HANDLE_VALUE, "GetModuleFileNameA path reopens");
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);

    /* 日文檔名 */
    h = CreateFileA(SJIS_TEST ".txt", GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    check(GetFileAttributesW(L"\x30c6\x30b9\x30c8.txt") != INVALID_FILE_ATTRIBUTES, "CreateFileA SJIS name -> real Unicode name");
    found = 0;
    h = FindFirstFileA("*.txt", &fd);
    if (h != INVALID_HANDLE_VALUE) {
        do { if (!strcmp(fd.cFileName, SJIS_TEST ".txt")) found = 1; } while (FindNextFileA(h, &fd));
        FindClose(h);
    }
    check(found, "FindFirstFileA returns SJIS name");

    /* 語言轉向 */
    check(read_file_a("data.txt", buf, sizeof buf) > 0 && !strcmp(buf, "zh"), "redirect lang\\zh-Hant\\data.txt");
    check(read_file_a("base_only.txt", buf, sizeof buf) > 0 && !strcmp(buf, "base"), "no redirect when lang file missing");

    /* 存檔依語言分開：UserData\ 讀寫都轉到 UserData\zh-Hant\ */
    CreateDirectoryA("UserData", NULL);
    h = CreateFileA("UserData\\save001.sud", GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (h != INVALID_HANDLE_VALUE) { DWORD k; WriteFile(h, "sv", 2, &k, NULL); CloseHandle(h); }
    check(GetFileAttributesW(L"UserData\\zh-Hant\\save001.sud") != INVALID_FILE_ATTRIBUTES &&
          GetFileAttributesW(L"UserData\\save001.sud") == INVALID_FILE_ATTRIBUTES, "save written to UserData\\zh-Hant");
    check(read_file_a("UserData\\save001.sud", buf, sizeof buf) == 2 && !strcmp(buf, "sv"), "save read back through redirect");
    found = 0;
    h = FindFirstFileA("UserData\\*.sud", &fd);
    if (h != INVALID_HANDLE_VALUE) { found = !strcmp(fd.cFileName, "save001.sud"); FindClose(h); }
    check(found, "FindFirstFileA lists language saves");
    check(CopyFileA("UserData\\save001.sud", "UserData\\save002.sud", FALSE) &&
          GetFileAttributesW(L"UserData\\zh-Hant\\save002.sud") != INVALID_FILE_ATTRIBUTES, "CopyFileA within save dir");

    /* 視窗標題：看系統內部存的 Unicode 標題（標題列實際顯示的就是它）。
     * GetWindowTextW 對 ANSI 視窗會經過系統語系來回轉換，在 cp1252 上本來就拿不回日文，不能用來驗證。 */
    hw = CreateWindowExA(0, "STATIC", SJIS_TEST, WS_POPUP, 0, 0, 10, 10, NULL, NULL, NULL, NULL);
    wbuf[0] = 0;
    InternalGetWindowText(hw, wbuf, 64);
    check(!lstrcmpW(wbuf, L"\x30c6\x30b9\x30c8"), "CreateWindowExA SJIS title");
    SetWindowTextA(hw, SJIS_A);
    InternalGetWindowText(hw, wbuf, 64);
    check(!lstrcmpW(wbuf, L"\x3042"), "SetWindowTextA SJIS");
    DestroyWindow(hw);

    /* 字型：日文名稱依 [fonts] 換成隨附字型，字型檔從 fonts\ 私有載入 */
    enum_found = 0;
    {
        LOGFONTA lf;
        ZeroMemory(&lf, sizeof lf);
        lf.lfCharSet = SHIFTJIS_CHARSET;
        lstrcpyA(lf.lfFaceName, SJIS_GOTHIC);
        dc = CreateCompatibleDC(NULL);
        EnumFontFamiliesExA(dc, &lf, on_font, 0, 0);
    }
    check(enum_found, "EnumFontFamiliesExA finds SJIS face name");
    font = CreateFontA(48, 0, 0, 0, FW_NORMAL, 0, 0, 0, SHIFTJIS_CHARSET, 0, 0, NONANTIALIASED_QUALITY, 0, SJIS_GOTHIC);
    SelectObject(dc, font);
    GetTextFaceW(dc, 64, wbuf);
    check(!lstrcmpW(wbuf, L"Noto Sans CJK TC"), "CreateFontA face mapped to private font ([fonts.zh-Hant] over [fonts])");
    {
        TEXTMETRICW tm;
        check(GetTextMetricsW(dc, &tm) && tm.tmWeight == 700, "font_weight overrides requested weight");
    }
    {   /* ?=：系統有的字型不換，沒有的才換 */
        HFONT f2 = CreateFontA(24, 0, 0, 0, FW_NORMAL, 0, 0, 0, ANSI_CHARSET, 0, 0, 0, 0, "Arial");
        HGDIOBJ old = SelectObject(dc, f2);
        GetTextFaceW(dc, 64, wbuf);
        check(!lstrcmpW(wbuf, L"Arial"), "?= keeps an installed font");
        SelectObject(dc, old); DeleteObject(f2);
        f2 = CreateFontA(24, 0, 0, 0, FW_NORMAL, 0, 0, 0, ANSI_CHARSET, 0, 0, 0, 0, "GalTL No Such Font");
        old = SelectObject(dc, f2);
        GetTextFaceW(dc, 64, wbuf);
        check(!lstrcmpW(wbuf, L"Noto Sans CJK TC"), "?= replaces a missing font");
        SelectObject(dc, old); DeleteObject(f2);
    }

    /* 借字：遊戲送「亜」的 SJIS，畫出來要是「们」 */
    p1 = render(dc, &b1, 0, SJIS_BORROWED, 2);
    p2 = render(dc, &b2, 1, W_REAL, 1);
    p3 = render(dc, &b3, 1, W_BORROWED, 1);
    check(!memcmp(p1, p2, 64 * 64 * 4), "TextOutA borrowed char draws real char");
    {   /* BGI 主路徑：引擎自己轉成 UTF-16 後 TextOutW 送借用字 */
        HBITMAP b4;
        void *p4 = render(dc, &b4, 2, W_BORROWED, 1);
        check(!memcmp(p4, p2, 64 * 64 * 4), "TextOutW borrowed char draws real char");
        DeleteObject(b4);
    }
    check(memcmp(p2, p3, 64 * 64 * 4) != 0, "real and borrowed glyphs differ (test is meaningful)");
    {
        SIZE a, w;
        GetTextExtentPoint32A(dc, SJIS_TEST, 6, &a);
        GetTextExtentPoint32W(dc, L"\x30c6\x30b9\x30c8", 3, &w);
        check(a.cx == w.cx && a.cx > 0, "GetTextExtentPoint32A measures SJIS");
    }
    {
        GLYPHMETRICS g1, g2;
        MAT2 m = {{0, 1}, {0, 0}, {0, 0}, {0, 1}};
        DWORD n1 = GetGlyphOutlineA(dc, 0x889f, GGO_BITMAP, &g1, 0, NULL, &m);
        DWORD n2 = GetGlyphOutlineW(dc, 0x4eec, GGO_BITMAP, &g2, 0, NULL, &m);
        check(n1 != GDI_ERROR && n1 == n2 && g1.gmBlackBoxX == g2.gmBlackBoxX && g1.gmBlackBoxY == g2.gmBlackBoxY,
              "GetGlyphOutlineA borrowed char -> real glyph");
    }
    majiro_font_menu();

    printf("%d failure(s)\n", failures);
    return failures;
}
