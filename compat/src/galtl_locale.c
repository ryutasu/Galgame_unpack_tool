/* galtl_locale: 免轉區相容元件（32 位元）。
 *
 * 放在遊戲資料夾、以遊戲本來就會載入的系統 DLL 名稱（winmm.dll 或 version.dll）出現，
 * 其餘匯出原封不動轉給系統的同名 DLL（見 gen_proxy.py）。載入時改寫遊戲模組的匯入表（IAT），
 * 接管依賴系統語系的 A 系列函式：
 *   - 字串與檔名一律用 codepage（預設 932）轉換，不看系統語系；
 *   - 畫字改走 W 版本，並依 galtl_charmap.json 把借用字換回真正的字（不再需要借字字型）；
 *   - 字型從 fonts\ 私有載入（FR_PRIVATE），字型名稱可依 [fonts] 對照替換；
 *   - 讀檔時若 lang\<語言>\<相對路徑> 存在就改讀它（原版封包不動，多語言並存）。
 * 設定：遊戲資料夾的 galtl_locale.ini（UTF-16LE），語言可被環境變數 GALTL_LANG 覆蓋（啟動檔用）。
 * 只用 Windows API 自行實作，不含第三方程式碼。
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdarg.h>

#define CFG_NAME L"galtl_locale.ini"
/* 遊戲資料夾（≤ MAX_PATH）再接 lang\<語言>\ 與檔名用的緩衝區：留足空間，組路徑不會越界 */
#define PATHBUF (MAX_PATH * 2 + 128)

static HMODULE g_self;
static UINT g_cp = 932;
static UINT g_pathcp = 932;  /* [locale] path_codepage=：路徑用的 codepage，0 = 系統 ACP（QLIE 的 Delphi RTL 依 ACP 切路徑） */
static LCID g_lcid = 0x0411;
static WCHAR g_dir[MAX_PATH];      /* 遊戲資料夾，結尾有 '\' */
static int g_dirlen;
static WCHAR g_lang[64];           /* 空字串 = 不轉向 */
static WCHAR g_ini[PATHBUF];
static WCHAR *g_charmap;           /* 65536 項：借用字 -> 真正的字；NULL = 無對照 */
static WCHAR *g_fontmap;           /* GetPrivateProfileSectionW 的 "原名=新名\0...\0\0" */
static HANDLE g_log = INVALID_HANDLE_VALUE;
static int g_weight = -1, g_quality = -1; /* 字重、平滑方式；-1 = 照遊戲要求 */

/* [locale] remember_w2a=1（KiriKiri）：引擎先把 Unicode 用系統 ACP 轉成 ANSI 再呼叫 A 版 UI 函式，
 * 碼頁沒有的字已經變成 ?。這裡記下最近幾筆「有字轉不出」的轉換結果，UI 函式收到位元組完全相同的字串時改用原本的 Unicode。 */
#define MEMO_N 64
#define MEMO_MAX 1024  /* 只記這個長度以內的字串（UI 字串都很短） */
static struct memo { char *a; int an; WCHAR *w; int wn; } g_memo[MEMO_N];
static int g_memo_next, g_memo_on;
static CRITICAL_SECTION g_memo_cs;
static WCHAR g_savedirs[256];      /* [save] dirs=：依語言分開的存檔資料夾，逗號分隔 */

/* ---------- 小工具 ---------- */

static void logw(const WCHAR *fmt, ...)
{
    WCHAR buf[1024 + 2];  /* wvsprintfW 最多寫 1024 字（含結尾），再接 "\r\n" */
    char out[(1024 + 2) * 3];
    DWORD n;
    va_list ap;
    if (g_log == INVALID_HANDLE_VALUE) return;
    va_start(ap, fmt);
    wvsprintfW(buf, fmt, ap);
    va_end(ap);
    lstrcatW(buf, L"\r\n");
    n = WideCharToMultiByte(CP_UTF8, 0, buf, -1, out, sizeof out, NULL, NULL);
    if (n) WriteFile(g_log, out, n - 1, &n, NULL);
}

static void *xalloc(SIZE_T n) { return HeapAlloc(GetProcessHeap(), 0, n); }
static void xfree(void *p) { if (p) HeapFree(GetProcessHeap(), 0, p); }

/* codepage 字串轉 UTF-16；n<0 表示以 0 結尾。回傳的字串以 0 結尾，*wn 為字數（不含結尾）。 */
static WCHAR *a2w_cp(UINT cp, LPCSTR s, int n, int *wn)
{
    int len;
    WCHAR *w;
    if (!s) return NULL;
    if (n < 0) n = lstrlenA(s);
    len = n ? MultiByteToWideChar(cp, 0, s, n, NULL, 0) : 0;
    w = xalloc((len + 1) * sizeof(WCHAR));
    if (!w) return NULL;
    if (len) MultiByteToWideChar(cp, 0, s, n, w, len);
    w[len] = 0;
    if (wn) *wn = len;
    return w;
}
#define a2w(s, n, wn) a2w_cp(g_cp, s, n, wn)
#define pa2w(s) a2w_cp(g_pathcp, s, -1, NULL)

/* UTF-16 轉 codepage，寫進 out（容量 cap 位元組，含結尾 0）。換不了的字（例如簡體路徑）回傳 FALSE。 */
static BOOL w2a_cp(UINT cp, LPCWSTR w, LPSTR out, int cap)
{
    BOOL lossy = FALSE;
    int n = WideCharToMultiByte(cp, 0, w, -1, out, cap, NULL, &lossy);
    if (!n && cap) out[0] = 0;
    return n && !lossy;
}
#define w2a(w, out, cap) w2a_cp(g_cp, w, out, cap)
#define pw2a(w, out, cap) w2a_cp(g_pathcp, w, out, cap)

/* 路徑專用：換不了時改用 8.3 短檔名，讓遊戲之後拿這個路徑回來開檔仍然開得到。 */
static void path_w2a(LPCWSTR w, LPSTR out, int cap)
{
    WCHAR s[MAX_PATH];
    if (pw2a(w, out, cap)) return;
    if (GetShortPathNameW(w, s, MAX_PATH) && pw2a(s, out, cap)) return;
    pw2a(w, out, cap);
}

static void apply_charmap(WCHAR *w, int n)
{
    int i;
    if (!g_charmap || !w) return;
    for (i = 0; i < n; i++)
        if (g_charmap[w[i]]) w[i] = g_charmap[w[i]];
}

/* 畫字用：轉成 UTF-16 並套用借字對照。 */
static WCHAR *text_w(LPCSTR s, int n, int *wn)
{
    WCHAR *w = a2w(s, n, wn);
    if (w) apply_charmap(w, *wn);
    return w;
}

/* ---------- 設定、借字表、字型 ---------- */

static void load_charmap_file(const WCHAR *path)
{
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    DWORD size, got, i;
    char *buf;
    WCHAR str[2][8];
    int which = 0, count = 0;
    if (f == INVALID_HANDLE_VALUE) return;
    size = GetFileSize(f, NULL);
    buf = xalloc(size + 1);
    if (buf && ReadFile(f, buf, size, &got, NULL)) {
        buf[got] = 0;
        if (!g_charmap) g_charmap = xalloc(65536 * sizeof(WCHAR));
        if (g_charmap) ZeroMemory(g_charmap, 65536 * sizeof(WCHAR));
        /* galtl_charmap.json 是 {"真正的字": "借用字", ...}：依序取出成對的字串 */
        for (i = 0; g_charmap && i < got; i++) {
            DWORD j;
            if (buf[i] != '"') continue;
            for (j = i + 1; j < got && buf[j] != '"'; j++) {}
            if (j >= got) break;
            str[which][0] = 0;
            if (j - i - 1 < 8 && j > i + 1) {
                int k = MultiByteToWideChar(CP_UTF8, 0, buf + i + 1, j - i - 1, str[which], 7);
                str[which][k] = 0;
                if (k != 1) str[which][0] = 0;  /* shortcut: 只收 BMP 單字，非 BMP 字需另做 UTF-16 代理對 */
            }
            if (which == 1 && str[0][0] && str[1][0]) {
                g_charmap[str[1][0]] = str[0][0];
                count++;
            }
            which ^= 1;
            i = j;
        }
    }
    xfree(buf);
    CloseHandle(f);
    logw(L"charmap %s: %d", path, count);
}

static void load_config(void)
{
    WCHAR p[PATHBUF];
    int n;
    n = GetModuleFileNameW(NULL, g_dir, MAX_PATH);
    while (n > 0 && g_dir[n - 1] != L'\\') n--;
    g_dir[n] = 0;
    g_dirlen = n;
    lstrcpyW(g_ini, g_dir);
    lstrcatW(g_ini, CFG_NAME);

    if (GetPrivateProfileIntW(L"locale", L"log", 0, g_ini)) {
        lstrcpyW(p, g_dir);
        lstrcatW(p, L"galtl_locale.log");
        g_log = CreateFileW(p, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, 0, NULL);
    }
    g_cp = GetPrivateProfileIntW(L"locale", L"codepage", 932, g_ini);
    g_pathcp = GetPrivateProfileIntW(L"locale", L"path_codepage", g_cp, g_ini);
    g_lcid = GetPrivateProfileIntW(L"locale", L"lcid", 0x0411, g_ini);
    if (!GetEnvironmentVariableW(L"GALTL_LANG", g_lang, 64))
        GetPrivateProfileStringW(L"locale", L"lang", L"", g_lang, 64, g_ini);

    GetPrivateProfileStringW(L"save", L"dirs", L"", g_savedirs, 256, g_ini);
    /* 字型對照：[fonts.<語言>] 優先（各語言用各自的字型），沒有就用 [fonts] */
    g_fontmap = xalloc(8192 * sizeof(WCHAR));
    wsprintfW(p, L"fonts.%s", g_lang);
    if (g_fontmap && !(g_lang[0] && GetPrivateProfileSectionW(p, g_fontmap, 8192, g_ini)) &&
        !GetPrivateProfileSectionW(L"fonts", g_fontmap, 8192, g_ini)) {
        xfree(g_fontmap);
        g_fontmap = NULL;
    }
    g_weight = GetPrivateProfileIntW(L"locale", L"font_weight", -1, g_ini);
    g_quality = GetPrivateProfileIntW(L"locale", L"font_quality", -1, g_ini);

    /* 借字表：語言資料夾優先，其次遊戲資料夾 */
    lstrcpyW(p, g_dir);
    if (g_lang[0]) {
        wsprintfW(p, L"%slang\\%s\\galtl_charmap.json", g_dir, g_lang);
        if (GetFileAttributesW(p) == INVALID_FILE_ATTRIBUTES) p[0] = 0;
    } else {
        p[0] = 0;
    }
    if (!p[0]) wsprintfW(p, L"%sgaltl_charmap.json", g_dir);
    load_charmap_file(p);
    logw(L"galtl_locale: dir=%s cp=%u lang=%s", g_dir, g_cp, g_lang);
}

static void add_fonts_in(const WCHAR *dir)
{
    WCHAR pat[PATHBUF], f[PATHBUF];
    WIN32_FIND_DATAW fd;
    HANDLE h;
    wsprintfW(pat, L"%s*", dir);
    h = FindFirstFileW(pat, &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        const WCHAR *ext = fd.cFileName + lstrlenW(fd.cFileName);
        while (ext > fd.cFileName && *ext != L'.') ext--;
        if (!lstrcmpiW(ext, L".ttf") || !lstrcmpiW(ext, L".ttc") || !lstrcmpiW(ext, L".otf")) {
            wsprintfW(f, L"%s%s", dir, fd.cFileName);
            logw(L"font %s: %d", f, AddFontResourceExW(f, FR_PRIVATE, NULL));
        }
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

static BOOL CALLBACK fonts_once(PINIT_ONCE o, PVOID p, PVOID *c)
{
    WCHAR d[PATHBUF];
    (void)o; (void)p; (void)c;
    wsprintfW(d, L"%sfonts\\", g_dir);
    add_fonts_in(d);
    if (g_lang[0]) {
        wsprintfW(d, L"%slang\\%s\\fonts\\", g_dir, g_lang);
        add_fonts_in(d);
    }
    return TRUE;
}

static void ensure_fonts(void)
{
    static INIT_ONCE once = INIT_ONCE_STATIC_INIT;
    InitOnceExecuteOnce(&once, fonts_once, NULL, NULL);
}

/* 依 [fonts] 把字型名稱換掉；"*" 是預設。有換回傳 TRUE。 */
static int CALLBACK font_found(const LOGFONTW *lf, const TEXTMETRICW *tm, DWORD type, LPARAM found)
{
    (void)lf; (void)tm; (void)type;
    *(BOOL *)found = TRUE;
    return 0;
}

/* 這台電腦（含私有載入的字型）有沒有這個字型家族；只記最近一次的結果，遊戲通常反覆建同一個字型 */
static BOOL font_installed(const WCHAR *face)
{
    static WCHAR last[LF_FACESIZE];
    static BOOL last_found;
    LOGFONTW lf = {0};
    HDC dc;
    if (last[0] && !lstrcmpiW(last, face)) return last_found;
    lf.lfCharSet = DEFAULT_CHARSET;
    lstrcpynW(lf.lfFaceName, face, LF_FACESIZE);
    last_found = FALSE;
    dc = GetDC(NULL);
    EnumFontFamiliesExW(dc, &lf, font_found, (LPARAM)&last_found, 0);
    ReleaseDC(NULL, dc);
    lstrcpynW(last, face, LF_FACESIZE);
    return last_found;
}

/* [fonts] 的鍵：字型名＝指定替換、*＝其餘全部替換、?＝原字型這台電腦沒有時才替換 */
static BOOL map_font(WCHAR *face)
{
    const WCHAR *e, *star = NULL, *missing = NULL;
    if (!g_fontmap) return FALSE;
    for (e = g_fontmap; *e; e += lstrlenW(e) + 1) {
        const WCHAR *eq = e;
        int klen;
        while (*eq && *eq != L'=') eq++;
        if (!*eq) continue;
        klen = (int)(eq - e);
        if (klen == 1 && e[0] == L'*') { star = eq + 1; continue; }
        if (klen == 1 && e[0] == L'?') { missing = eq + 1; continue; }
        if (klen == lstrlenW(face) && CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, e, klen, face, klen) == CSTR_EQUAL) {
            lstrcpynW(face, eq + 1, LF_FACESIZE);
            return TRUE;
        }
    }
    if (star) { lstrcpynW(face, star, LF_FACESIZE); return TRUE; }
    if (missing && face[0] && !font_installed(face)) { lstrcpynW(face, missing, LF_FACESIZE); return TRUE; }
    return FALSE;
}

/* 從 out 的遊戲資料夾之後逐層建立資料夾，不含最後一段 */
static void make_parents(WCHAR *out)
{
    WCHAR *q;
    for (q = out + g_dirlen; *q; q++) {
        if (*q != L'\\') continue;
        *q = 0;
        CreateDirectoryW(out, NULL);
        *q = L'\\';
    }
}

/* 存檔資料夾（[save] dirs=）：rel 以其中一個開頭時回傳它的長度，否則 0 */
static int save_prefix(const WCHAR *rel)
{
    const WCHAR *e = g_savedirs, *c;
    while (*e) {
        int n;
        for (c = e; *c && *c != L','; c++) {}
        n = (int)(c - e);
        if (n && CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, rel, n, e, n) == CSTR_EQUAL &&
            (rel[n] == 0 || rel[n] == L'\\'))
            return n;
        e = *c ? c + 1 : c;
    }
    return 0;
}

/* 遊戲資料夾內的路徑轉向，out 容量 MAX_PATH：
 *   存檔資料夾 <dir>\... -> <dir>\<語言>\...（讀寫都轉，存檔依語言分開；write 時先建好上層資料夾）
 *   其他檔案：只在讀取時，若 lang\<語言>\<相對路徑> 存在就改讀它。 */
static const WCHAR *map_path(const WCHAR *in, WCHAR *out, BOOL write)
{
    WCHAR full[MAX_PATH];
    const WCHAR *rel;
    int n;
    if (!g_lang[0] || !in) return in;
    if (!GetFullPathNameW(in, MAX_PATH, full, NULL)) return in;
    if (CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, full, g_dirlen, g_dir, g_dirlen) != CSTR_EQUAL) return in;
    rel = full + g_dirlen;
    if (lstrlenW(g_dir) + lstrlenW(g_lang) + lstrlenW(rel) + 7 >= MAX_PATH) return in;
    n = save_prefix(rel);
    if (n) {
        lstrcpynW(out, full, g_dirlen + n + 1);
        lstrcatW(out, L"\\");
        lstrcatW(out, g_lang);
        lstrcatW(out, rel + n);
        if (write) make_parents(out);
        return out;
    }
    if (write) return in;
    if (CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, rel, 5, L"lang\\", 5) == CSTR_EQUAL) return in;
    wsprintfW(out, L"%slang\\%s\\%s", g_dir, g_lang, rel);
    if (GetFileAttributesW(out) == INVALID_FILE_ATTRIBUTES) return in;
    logw(L"redirect %s", rel);
    return out;
}

/* ---------- 語系查詢 ---------- */

static UINT map_cp(UINT cp) { return (cp == CP_ACP || cp == CP_OEMCP || cp == CP_THREAD_ACP) ? g_cp : cp; }
static LCID map_lcid(LCID l)
{
    return (l == LOCALE_USER_DEFAULT || l == LOCALE_SYSTEM_DEFAULT || l == 0 ||
            l == GetUserDefaultLCID() || l == GetSystemDefaultLCID()) ? g_lcid : l;
}

static UINT WINAPI h_GetACP(void) { return g_cp ? g_cp : GetACP(); }  /* codepage=0：照系統 */
static UINT WINAPI h_GetOEMCP(void) { return g_cp ? g_cp : GetOEMCP(); }
static BOOL WINAPI h_GetCPInfo(UINT cp, LPCPINFO i) { return GetCPInfo(map_cp(cp), i); }
static BOOL WINAPI h_IsDBCSLeadByte(BYTE b) { return IsDBCSLeadByteEx(g_cp, b); }
static LANGID WINAPI h_GetLangID(void) { return LANGIDFROMLCID(g_lcid); }
static LCID WINAPI h_GetLCID(void) { return g_lcid; }

static int WINAPI h_MultiByteToWideChar(UINT cp, DWORD f, LPCCH s, int n, LPWSTR w, int wn)
{
    return MultiByteToWideChar(map_cp(cp), f, s, n, w, wn);
}

static void memo_put(const char *a, int an, LPCWCH w, int wn)
{
    struct memo *m;
    if (an <= 0 || an > MEMO_MAX) return;
    if (wn < 0) wn = lstrlenW(w) + 1;
    while (an > 0 && !a[an - 1]) an--;  /* 結尾的 0 不算：查表時用字串本身比對 */
    while (wn > 0 && !w[wn - 1]) wn--;
    if (!an) return;
    EnterCriticalSection(&g_memo_cs);
    m = &g_memo[g_memo_next];
    g_memo_next = (g_memo_next + 1) % MEMO_N;
    xfree(m->a);
    xfree(m->w);
    m->a = xalloc(an);
    m->w = xalloc((wn + 1) * sizeof(WCHAR));
    if (m->a && m->w) {
        CopyMemory(m->a, a, an);
        CopyMemory(m->w, w, wn * sizeof(WCHAR));
        m->w[wn] = 0;
        m->an = an;
        m->wn = wn;
    } else {
        xfree(m->a); xfree(m->w);
        m->a = NULL; m->w = NULL; m->an = 0;
    }
    LeaveCriticalSection(&g_memo_cs);
}

/* 位元組完全相同（長度也相同）才回傳原本的 Unicode（新配置的副本），否則 NULL。最新的紀錄優先。 */
static WCHAR *memo_get(LPCSTR a, int an, int *wn)
{
    int i, k;
    WCHAR *r = NULL;
    if (!g_memo_on || !a) return NULL;
    if (an < 0) an = lstrlenA(a);
    EnterCriticalSection(&g_memo_cs);
    for (i = 1; i <= MEMO_N && !r; i++) {
        struct memo *m = &g_memo[(g_memo_next - i + MEMO_N) % MEMO_N];
        if (!m->a || m->an != an || memcmp(m->a, a, an)) continue;
        r = xalloc((m->wn + 1) * sizeof(WCHAR));
        if (r) {
            for (k = 0; k <= m->wn; k++) r[k] = m->w[k];
            if (wn) *wn = m->wn;
        }
    }
    LeaveCriticalSection(&g_memo_cs);
    return r;
}

static int WINAPI h_WideCharToMultiByte(UINT cp, DWORD f, LPCWCH w, int wn, LPSTR s, int n, LPCCH d, LPBOOL u)
{
    BOOL lossy = FALSE;
    int r;
    UINT orig = cp;
    cp = map_cp(cp);
    if (cp == CP_UTF8 || cp == CP_UTF7) return WideCharToMultiByte(cp, f, w, wn, s, n, NULL, NULL);
    if (!g_memo_on || !s || !n || (orig != CP_ACP && orig != CP_THREAD_ACP))
        return WideCharToMultiByte(cp, f, w, wn, s, n, d, u);
    r = WideCharToMultiByte(cp, f, w, wn, s, n, d, u ? u : &lossy);
    if (u) lossy = *u;
    if (r > 0 && lossy) memo_put(s, r, w, wn);
    return r;
}

static int WINAPI h_GetLocaleInfoA(LCID l, LCTYPE t, LPSTR out, int cap)
{
    WCHAR w[256];
    char tmp[512];
    int n;
    if (!GetLocaleInfoW(map_lcid(l), t, w, 256)) return 0;
    n = WideCharToMultiByte(g_cp, 0, w, -1, tmp, sizeof tmp, NULL, NULL);
    if (!cap) return n;
    if (n > cap) { SetLastError(ERROR_INSUFFICIENT_BUFFER); return 0; }
    CopyMemory(out, tmp, n);
    return n;
}

static LPSTR WINAPI h_CharNextA(LPCSTR p) { return CharNextExA((WORD)g_cp, p, 0); }

/* ---------- 檔案 ---------- */

static HANDLE WINAPI h_CreateFileA(LPCSTR name, DWORD acc, DWORD share, LPSECURITY_ATTRIBUTES sa,
                                  DWORD disp, DWORD flags, HANDLE tmpl)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    const WCHAR *p = w;
    HANDLE h;
    if (!w) return CreateFileA(name, acc, share, sa, disp, flags, tmpl);
    p = map_path(w, buf, (acc & (GENERIC_WRITE | GENERIC_ALL | FILE_WRITE_DATA | FILE_APPEND_DATA)) != 0);
    h = CreateFileW(p, acc, share, sa, disp, flags, tmpl);
    xfree(w);
    return h;
}

/* W 版開檔（KiriKiri 以 GetProcAddress 取得）：只做語言轉向，[locale] redirect_w=1 時才接管 */
static HANDLE WINAPI h_CreateFileW(LPCWSTR name, DWORD acc, DWORD share, LPSECURITY_ATTRIBUTES sa,
                                  DWORD disp, DWORD flags, HANDLE tmpl)
{
    WCHAR buf[MAX_PATH];
    BOOL write = (acc & (GENERIC_WRITE | GENERIC_ALL | FILE_WRITE_DATA | FILE_APPEND_DATA)) != 0;
    return CreateFileW(map_path(name, buf, write), acc, share, sa, disp, flags, tmpl);
}

static HANDLE WINAPI h_FindFirstFileW(LPCWSTR name, LPWIN32_FIND_DATAW fd)
{
    WCHAR buf[MAX_PATH];
    return FindFirstFileW(map_path(name, buf, FALSE), fd);
}

static DWORD WINAPI h_GetFileAttributesW(LPCWSTR name)
{
    WCHAR buf[MAX_PATH];
    return GetFileAttributesW(map_path(name, buf, FALSE));
}

static void fd_w2a(const WIN32_FIND_DATAW *w, LPWIN32_FIND_DATAA a)
{
    CopyMemory(a, w, FIELD_OFFSET(WIN32_FIND_DATAA, cFileName));
    pw2a(w->cFileName, a->cFileName, MAX_PATH);
    if (!pw2a(w->cAlternateFileName, a->cAlternateFileName, 14)) a->cAlternateFileName[0] = 0;
}

static HANDLE WINAPI h_FindFirstFileA(LPCSTR name, LPWIN32_FIND_DATAA fd)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    WIN32_FIND_DATAW fw;
    HANDLE h;
    if (!w) return FindFirstFileA(name, fd);
    h = FindFirstFileW(map_path(w, buf, FALSE), &fw);
    xfree(w);
    if (h != INVALID_HANDLE_VALUE) fd_w2a(&fw, fd);
    return h;
}

static BOOL WINAPI h_FindNextFileA(HANDLE h, LPWIN32_FIND_DATAA fd)
{
    WIN32_FIND_DATAW fw;
    if (!FindNextFileW(h, &fw)) return FALSE;
    fd_w2a(&fw, fd);
    return TRUE;
}

static DWORD WINAPI h_GetFileAttributesA(LPCSTR name)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    DWORD r;
    if (!w) return GetFileAttributesA(name);
    r = GetFileAttributesW(map_path(w, buf, FALSE));
    xfree(w);
    return r;
}

static BOOL WINAPI h_CreateDirectoryA(LPCSTR name, LPSECURITY_ATTRIBUTES sa)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    BOOL r = w ? CreateDirectoryW(map_path(w, buf, TRUE), sa) : CreateDirectoryA(name, sa);
    xfree(w);
    return r;
}

static BOOL WINAPI h_DeleteFileA(LPCSTR name)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    BOOL r = w ? DeleteFileW(map_path(w, buf, TRUE)) : DeleteFileA(name);
    xfree(w);
    return r;
}

static BOOL WINAPI h_SetFileAttributesA(LPCSTR name, DWORD a)
{
    WCHAR buf[MAX_PATH], *w = pa2w(name);
    BOOL r = w ? SetFileAttributesW(map_path(w, buf, TRUE), a) : SetFileAttributesA(name, a);
    xfree(w);
    return r;
}

static BOOL WINAPI h_MoveFileA(LPCSTR from, LPCSTR to)
{
    WCHAR b1[MAX_PATH], b2[MAX_PATH], *a = pa2w(from), *b = pa2w(to);
    BOOL r = (a && b) ? MoveFileW(map_path(a, b1, TRUE), map_path(b, b2, TRUE)) : MoveFileA(from, to);
    xfree(a);
    xfree(b);
    return r;
}

static BOOL WINAPI h_CopyFileA(LPCSTR from, LPCSTR to, BOOL fail)
{
    WCHAR b1[MAX_PATH], b2[MAX_PATH], *a = pa2w(from), *b = pa2w(to);
    BOOL r = (a && b) ? CopyFileW(map_path(a, b1, FALSE), map_path(b, b2, TRUE), fail) : CopyFileA(from, to, fail);
    xfree(a);
    xfree(b);
    return r;
}

static BOOL WINAPI h_SetCurrentDirectoryA(LPCSTR name)
{
    WCHAR *w = pa2w(name);
    BOOL r = w ? SetCurrentDirectoryW(w) : SetCurrentDirectoryA(name);
    xfree(w);
    return r;
}

/* A 版「取得路徑」共用：回傳寫入的位元組數（不含結尾），容量不足時回傳需要的大小（含結尾）。 */
static DWORD put_path(LPCWSTR w, LPSTR out, DWORD cap)
{
    char tmp[MAX_PATH * 2];
    DWORD n;
    path_w2a(w, tmp, sizeof tmp);
    n = lstrlenA(tmp);
    if (n + 1 > cap) return n + 1;
    CopyMemory(out, tmp, n + 1);
    return n;
}

static DWORD WINAPI h_GetCurrentDirectoryA(DWORD cap, LPSTR out)
{
    WCHAR w[MAX_PATH];
    if (!GetCurrentDirectoryW(MAX_PATH, w)) return 0;
    return put_path(w, out, cap);
}

static DWORD WINAPI h_GetModuleFileNameA(HMODULE m, LPSTR out, DWORD cap)
{
    WCHAR w[MAX_PATH];
    char tmp[MAX_PATH * 2];
    DWORD n;
    if (!GetModuleFileNameW(m, w, MAX_PATH)) return 0;
    path_w2a(w, tmp, sizeof tmp);
    n = lstrlenA(tmp);
    if (!cap) return 0;
    if (n >= cap) {  /* 與系統行為一致：截斷並回傳 cap */
        CopyMemory(out, tmp, cap - 1);
        out[cap - 1] = 0;
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        return cap;
    }
    CopyMemory(out, tmp, n + 1);
    return n;
}

static DWORD WINAPI h_GetFullPathNameA(LPCSTR name, DWORD cap, LPSTR out, LPSTR *part)
{
    WCHAR full[MAX_PATH], *w = pa2w(name);
    DWORD n;
    if (!w) return GetFullPathNameA(name, cap, out, part);
    n = GetFullPathNameW(w, MAX_PATH, full, NULL);
    xfree(w);
    if (!n) return 0;
    n = put_path(full, out, cap);
    if (n < cap && part) {
        LPSTR q = out, last = NULL;
        for (; *q; q = CharNextExA((WORD)g_pathcp, q, 0))
            if (*q == '\\') last = q;
        *part = (last && last[1]) ? last + 1 : NULL;
    }
    return n;
}

static int patch_module(HMODULE m);

static int in_game_dir(HMODULE m)
{
    WCHAR p[MAX_PATH];
    return m && m != g_self && GetModuleFileNameW(m, p, MAX_PATH) &&
           CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, p, g_dirlen, g_dir, g_dirlen) == CSTR_EQUAL;
}

static HMODULE after_load(HMODULE m)
{
    if (in_game_dir(m)) patch_module(m);
    return m;
}

static HMODULE WINAPI h_LoadLibraryExW(LPCWSTR n, HANDLE f, DWORD fl)
{
    return after_load(LoadLibraryExW(n, f, fl));
}

static HMODULE WINAPI h_LoadLibraryW(LPCWSTR n) { return h_LoadLibraryExW(n, NULL, 0); }

static HMODULE WINAPI h_LoadLibraryExA(LPCSTR n, HANDLE f, DWORD fl)
{
    WCHAR *w = pa2w(n);
    HMODULE m = w ? h_LoadLibraryExW(w, f, fl) : after_load(LoadLibraryExA(n, f, fl));
    xfree(w);
    return m;
}

static HMODULE WINAPI h_LoadLibraryA(LPCSTR n) { return h_LoadLibraryExA(n, NULL, 0); }

/* ---------- 視窗 ---------- */

/* UI 字串轉 UTF-16：先查 remember_w2a 的紀錄，沒有才照 codepage 轉 */
static WCHAR *ui_w(LPCSTR s, int n, int *wn)
{
    WCHAR *w = memo_get(s, n, wn);
    return w ? w : a2w(s, n, wn);
}

static void set_text_w(HWND h, LPCSTR s)
{
    WCHAR *w = ui_w(s, -1, NULL);
    /* 直接交給 DefWindowProcW：繞過 ANSI 視窗程序用系統語系轉換造成的亂碼 */
    if (w) DefWindowProcW(h, WM_SETTEXT, 0, (LPARAM)w);
    xfree(w);
}

static HWND WINAPI h_CreateWindowExA(DWORD ex, LPCSTR cls, LPCSTR title, DWORD st, int x, int y, int cx, int cy,
                                    HWND parent, HMENU menu, HINSTANCE inst, LPVOID param)
{
    HWND h = CreateWindowExA(ex, cls, title, st, x, y, cx, cy, parent, menu, inst, param);
    if (h && title && HIWORD(title)) set_text_w(h, title);
    return h;
}

static BOOL WINAPI h_SetWindowTextA(HWND h, LPCSTR s)
{
    DWORD pid = 0;
    GetWindowThreadProcessId(h, &pid);
    if (pid != GetCurrentProcessId() || !s) return SetWindowTextA(h, s);
    set_text_w(h, s);
    return TRUE;
}

static BOOL WINAPI h_SetDlgItemTextA(HWND d, int id, LPCSTR s)
{
    HWND h = GetDlgItem(d, id);
    return h ? h_SetWindowTextA(h, s) : FALSE;
}

static int WINAPI h_MessageBoxA(HWND h, LPCSTR text, LPCSTR cap, UINT t)
{
    WCHAR *a = ui_w(text, -1, NULL), *b = ui_w(cap, -1, NULL);
    int r = MessageBoxW(h, a, b, t);
    xfree(a);
    xfree(b);
    return r;
}

/* 選單：字串項目改走 W 版（MENUITEMINFOA 與 W 版的欄位配置相同，只有 dwTypeData 的字串型別不同） */
static BOOL menu_call(HMENU m, UINT item, BOOL bypos, LPCMENUITEMINFOA mi, BOOL set)
{
    MENUITEMINFOW w;
    WCHAR *t = NULL;
    BOOL r;
    if (!mi || mi->cbSize < sizeof(MENUITEMINFOA) || !mi->dwTypeData ||
        !((mi->fMask & MIIM_STRING) || ((mi->fMask & MIIM_TYPE) && !(mi->fType & (MFT_BITMAP | MFT_SEPARATOR | MFT_OWNERDRAW)))))
        return set ? SetMenuItemInfoA(m, item, bypos, mi) : InsertMenuItemA(m, item, bypos, mi);
    CopyMemory(&w, mi, sizeof w);
    w.cbSize = sizeof w;
    t = ui_w(mi->dwTypeData, -1, NULL);
    if (!t) return set ? SetMenuItemInfoA(m, item, bypos, mi) : InsertMenuItemA(m, item, bypos, mi);
    w.dwTypeData = t;
    w.cch = lstrlenW(t);
    r = set ? SetMenuItemInfoW(m, item, bypos, &w) : InsertMenuItemW(m, item, bypos, &w);
    xfree(t);
    return r;
}

static BOOL WINAPI h_InsertMenuItemA(HMENU m, UINT item, BOOL bypos, LPCMENUITEMINFOA mi) { return menu_call(m, item, bypos, mi, FALSE); }
static BOOL WINAPI h_SetMenuItemInfoA(HMENU m, UINT item, BOOL bypos, LPCMENUITEMINFOA mi) { return menu_call(m, item, bypos, mi, TRUE); }

static BOOL WINAPI h_InsertMenuA(HMENU m, UINT pos, UINT fl, UINT_PTR id, LPCSTR s)
{
    WCHAR *w;
    BOOL r;
    if ((fl & (MF_BITMAP | MF_OWNERDRAW | MF_SEPARATOR)) || !s || !HIWORD(s)) return InsertMenuA(m, pos, fl, id, s);
    w = ui_w(s, -1, NULL);
    if (!w) return InsertMenuA(m, pos, fl, id, s);
    r = InsertMenuW(m, pos, fl, id, w);
    xfree(w);
    return r;
}

/* ---------- 字型 ---------- */

static void lf_a2w(const LOGFONTA *a, LOGFONTW *w, BOOL *mapped)
{
    CopyMemory(w, a, FIELD_OFFSET(LOGFONTA, lfFaceName));
    w->lfFaceName[0] = 0;
    {
        WCHAR *m = memo_get(a->lfFaceName, -1, NULL);  /* KiriKiri：字型名在系統碼頁轉不出時用原本的名稱 */
        if (m) { lstrcpynW(w->lfFaceName, m, LF_FACESIZE); xfree(m); }
        else MultiByteToWideChar(g_cp, 0, a->lfFaceName, -1, w->lfFaceName, LF_FACESIZE);
    }
    w->lfFaceName[LF_FACESIZE - 1] = 0;
    *mapped = map_font(w->lfFaceName);
    if (g_weight >= 0) w->lfWeight = g_weight;
    if (g_quality >= 0) w->lfQuality = (BYTE)g_quality;
    if (*mapped) w->lfCharSet = DEFAULT_CHARSET;  /* 讓替換後的字型名稱優先於字元集 */
}

static HFONT WINAPI h_CreateFontIndirectA(const LOGFONTA *a)
{
    LOGFONTW w;
    BOOL mapped;
    if (!a) return CreateFontIndirectA(a);
    ensure_fonts();
    lf_a2w(a, &w, &mapped);
    if (mapped) logw(L"font -> %s", w.lfFaceName);
    return CreateFontIndirectW(&w);
}

static HFONT WINAPI h_CreateFontA(int h, int w, int esc, int ori, int wt, DWORD it, DWORD ul, DWORD so, DWORD cs,
                                 DWORD op, DWORD cp, DWORD q, DWORD pf, LPCSTR face)
{
    LOGFONTA lf;
    lf.lfHeight = h; lf.lfWidth = w; lf.lfEscapement = esc; lf.lfOrientation = ori; lf.lfWeight = wt;
    lf.lfItalic = (BYTE)it; lf.lfUnderline = (BYTE)ul; lf.lfStrikeOut = (BYTE)so; lf.lfCharSet = (BYTE)cs;
    lf.lfOutPrecision = (BYTE)op; lf.lfClipPrecision = (BYTE)cp; lf.lfQuality = (BYTE)q; lf.lfPitchAndFamily = (BYTE)pf;
    lf.lfFaceName[0] = 0;
    if (face) lstrcpynA(lf.lfFaceName, face, LF_FACESIZE);
    return h_CreateFontIndirectA(&lf);
}

static int WINAPI h_AddFontResourceA(LPCSTR name)
{
    WCHAR *w = pa2w(name);
    int r;
    ensure_fonts();
    r = w ? AddFontResourceW(w) : AddFontResourceA(name);
    xfree(w);
    return r;
}

static BOOL WINAPI h_RemoveFontResourceA(LPCSTR name)
{
    WCHAR *w = pa2w(name);
    BOOL r = w ? RemoveFontResourceW(w) : RemoveFontResourceA(name);
    xfree(w);
    return r;
}

struct enum_ctx {
    FONTENUMPROCA proc;
    LPARAM lp;
    const char *orig;   /* 有替換時回報原本要求的名稱，讓遊戲的字型檢查通過 */
};

static void tm_w2a(const TEXTMETRICW *w, TEXTMETRICA *a)
{
    a->tmHeight = w->tmHeight; a->tmAscent = w->tmAscent; a->tmDescent = w->tmDescent;
    a->tmInternalLeading = w->tmInternalLeading; a->tmExternalLeading = w->tmExternalLeading;
    a->tmAveCharWidth = w->tmAveCharWidth; a->tmMaxCharWidth = w->tmMaxCharWidth; a->tmWeight = w->tmWeight;
    a->tmOverhang = w->tmOverhang; a->tmDigitizedAspectX = w->tmDigitizedAspectX;
    a->tmDigitizedAspectY = w->tmDigitizedAspectY;
    a->tmFirstChar = w->tmFirstChar > 0xFF ? 0xFF : (BYTE)w->tmFirstChar;
    a->tmLastChar = w->tmLastChar > 0xFF ? 0xFF : (BYTE)w->tmLastChar;
    a->tmDefaultChar = w->tmDefaultChar > 0xFF ? 0x1F : (BYTE)w->tmDefaultChar;
    a->tmBreakChar = w->tmBreakChar > 0xFF ? 0x20 : (BYTE)w->tmBreakChar;
    a->tmItalic = w->tmItalic; a->tmUnderlined = w->tmUnderlined; a->tmStruckOut = w->tmStruckOut;
    a->tmPitchAndFamily = w->tmPitchAndFamily; a->tmCharSet = w->tmCharSet;
}

static int CALLBACK enum_thunk(const LOGFONTW *lfw, const TEXTMETRICW *tmw, DWORD type, LPARAM lp)
{
    struct enum_ctx *c = (struct enum_ctx *)lp;
    const ENUMLOGFONTEXW *ew = (const ENUMLOGFONTEXW *)lfw;
    const NEWTEXTMETRICEXW *nw = (const NEWTEXTMETRICEXW *)tmw;
    ENUMLOGFONTEXA ea;
    NEWTEXTMETRICEXA na;
    ZeroMemory(&ea, sizeof ea);
    ZeroMemory(&na, sizeof na);
    CopyMemory(&ea.elfLogFont, &ew->elfLogFont, FIELD_OFFSET(LOGFONTA, lfFaceName));
    w2a(ew->elfLogFont.lfFaceName, ea.elfLogFont.lfFaceName, LF_FACESIZE);
    w2a(ew->elfFullName, (char *)ea.elfFullName, LF_FULLFACESIZE);
    w2a(ew->elfStyle, (char *)ea.elfStyle, LF_FACESIZE);
    w2a(ew->elfScript, (char *)ea.elfScript, LF_FACESIZE);
    if (c->orig) {
        lstrcpynA(ea.elfLogFont.lfFaceName, c->orig, LF_FACESIZE);
        lstrcpynA((char *)ea.elfFullName, c->orig, LF_FULLFACESIZE);
    }
    tm_w2a((const TEXTMETRICW *)&nw->ntmTm, (TEXTMETRICA *)&na.ntmTm);
    if (type & TRUETYPE_FONTTYPE) {
        na.ntmTm.ntmFlags = nw->ntmTm.ntmFlags; na.ntmTm.ntmSizeEM = nw->ntmTm.ntmSizeEM;
        na.ntmTm.ntmCellHeight = nw->ntmTm.ntmCellHeight; na.ntmTm.ntmAvgWidth = nw->ntmTm.ntmAvgWidth;
        na.ntmFontSig = nw->ntmFontSig;
    }
    return c->proc((LOGFONTA *)&ea, (TEXTMETRICA *)&na, type, c->lp);
}

static int WINAPI h_EnumFontFamiliesExA(HDC dc, LPLOGFONTA lf, FONTENUMPROCA proc, LPARAM lp, DWORD fl)
{
    LOGFONTW w;
    BOOL mapped;
    struct enum_ctx c;
    if (!lf || !proc) return EnumFontFamiliesExA(dc, lf, proc, lp, fl);
    ensure_fonts();
    lf_a2w(lf, &w, &mapped);
    if (!lf->lfFaceName[0] && mapped) {  /* 列全部字型（QLIE 建字型清單）：不能被 * 換成只列一個 */
        lstrcpynW(w.lfFaceName, L"", LF_FACESIZE);
        mapped = FALSE;
    }
    if (mapped) w.lfCharSet = lf->lfCharSet;  /* 列舉時保留遊戲要求的字元集 */
    c.proc = proc; c.lp = lp; c.orig = mapped ? lf->lfFaceName : NULL;
    return EnumFontFamiliesExW(dc, &w, enum_thunk, (LPARAM)&c, fl);
}

/* EnumFontsA（KiriKiri 列字型）：改走 EnumFontFamiliesExW，名稱照 codepage 轉回；私有載入的字型也會列出 */
static int WINAPI h_EnumFontsA(HDC dc, LPCSTR face, FONTENUMPROCA proc, LPARAM lp)
{
    LOGFONTA lf;
    ZeroMemory(&lf, sizeof lf);
    lf.lfCharSet = DEFAULT_CHARSET;
    if (face) lstrcpynA(lf.lfFaceName, face, LF_FACESIZE);
    return h_EnumFontFamiliesExA(dc, &lf, proc, lp, 0);
}

/* EnumFontFamiliesA（Majiro 設定畫面列字型，回呼只收 SHIFTJIS_CHARSET）：改走 W 版，名稱照 codepage 轉回。
 * 列全部時每個家族只回報一次（支援日文的以 SHIFTJIS 回報，其餘回報第一個字元集，比照原函式），
 * [fonts] 指定的原名與替換字型一律以 SHIFTJIS 回報：繁簡中文 Windows 上沒有日文字型、
 * 私有載入的字型不以 SHIFTJIS 回報時，選單裡照樣選得到，選了也會換成隨附字型。 */
struct fam_ctx {
    FONTENUMPROCA proc;
    LPARAM lp;
    WCHAR (*seen)[LF_FACESIZE];
    int n, cap, ret;
    const WCHAR *report;  /* 非 NULL：補上的項目，以這個名稱、SHIFTJIS 回報一次 */
};

static BOOL fam_first(struct fam_ctx *f, const WCHAR *name)
{
    int i;
    for (i = 0; i < f->n; i++)
        if (!lstrcmpiW(f->seen[i], name)) return FALSE;
    if (f->n == f->cap) {
        int cap = f->cap ? f->cap * 2 : 256;
        void *p = f->seen ? HeapReAlloc(GetProcessHeap(), 0, f->seen, cap * sizeof *f->seen) : xalloc(cap * sizeof *f->seen);
        if (!p) return TRUE;
        f->seen = p;
        f->cap = cap;
    }
    lstrcpynW(f->seen[f->n++], name, LF_FACESIZE);
    return TRUE;
}

static int CALLBACK fam_thunk(const LOGFONTW *lfw, const TEXTMETRICW *tmw, DWORD type, LPARAM lp)
{
    struct fam_ctx *f = (struct fam_ctx *)lp;
    struct enum_ctx c;
    ENUMLOGFONTEXW e = *(const ENUMLOGFONTEXW *)lfw;
    NEWTEXTMETRICEXW t = *(const NEWTEXTMETRICEXW *)tmw;
    char orig[LF_FACESIZE];
    if (!fam_first(f, f->report ? f->report : lfw->lfFaceName)) return 1;
    c.proc = f->proc; c.lp = f->lp; c.orig = NULL;
    if (f->report) {
        w2a(f->report, orig, LF_FACESIZE);
        c.orig = orig;
        e.elfLogFont.lfCharSet = SHIFTJIS_CHARSET;
        t.ntmTm.tmCharSet = SHIFTJIS_CHARSET;
    }
    f->ret = enum_thunk((LOGFONTW *)&e, (TEXTMETRICW *)&t, type, (LPARAM)&c);
    return f->report ? 0 : f->ret;  /* 補上的項目只回報一筆 */
}

static void fam_extra(HDC dc, struct fam_ctx *f, const WCHAR *report, const WCHAR *face)
{
    LOGFONTW lf;
    if (!f->ret) return;
    ZeroMemory(&lf, sizeof lf);
    lf.lfCharSet = DEFAULT_CHARSET;
    lstrcpynW(lf.lfFaceName, face, LF_FACESIZE);
    f->report = report;
    EnumFontFamiliesExW(dc, &lf, fam_thunk, (LPARAM)f, 0);
    f->report = NULL;
}

static int WINAPI h_EnumFontFamiliesA(HDC dc, LPCSTR face, FONTENUMPROCA proc, LPARAM lp)
{
    struct fam_ctx f;
    LOGFONTW lf;
    const WCHAR *e;
    if (!proc) return EnumFontFamiliesA(dc, face, proc, lp);
    if (face && face[0]) {  /* 列某個家族的各樣式：同 EnumFontsA */
        LOGFONTA a;
        ZeroMemory(&a, sizeof a);
        a.lfCharSet = DEFAULT_CHARSET;
        lstrcpynA(a.lfFaceName, face, LF_FACESIZE);
        return h_EnumFontFamiliesExA(dc, &a, proc, lp, 0);
    }
    ensure_fonts();
    ZeroMemory(&f, sizeof f);
    f.proc = proc; f.lp = lp; f.ret = 1;
    ZeroMemory(&lf, sizeof lf);
    lf.lfCharSet = SHIFTJIS_CHARSET;
    EnumFontFamiliesExW(dc, &lf, fam_thunk, (LPARAM)&f, 0);
    for (e = g_fontmap; e && *e && f.ret; e += lstrlenW(e) + 1) {  /* 在其餘字元集之前：替換字型要以 SHIFTJIS 回報 */
        WCHAR key[LF_FACESIZE];
        const WCHAR *eq = e;
        while (*eq && *eq != L'=') eq++;
        if (!*eq || !eq[1]) continue;
        lstrcpynW(key, e, (int)(eq - e) + 1 < LF_FACESIZE ? (int)(eq - e) + 1 : LF_FACESIZE);
        if (lstrcmpW(key, L"*") && lstrcmpW(key, L"?")) fam_extra(dc, &f, key, eq + 1);
        fam_extra(dc, &f, eq + 1, eq + 1);
    }
    lf.lfCharSet = DEFAULT_CHARSET;
    if (f.ret) EnumFontFamiliesExW(dc, &lf, fam_thunk, (LPARAM)&f, 0);
    xfree(f.seen);
    return f.ret;
}

/* ---------- 畫字 ---------- */

static BOOL WINAPI h_TextOutA(HDC dc, int x, int y, LPCSTR s, int n)
{
    int wn;
    WCHAR *w = text_w(s, n, &wn);
    BOOL r = w ? TextOutW(dc, x, y, w, wn) : TextOutA(dc, x, y, s, n);
    xfree(w);
    return r;
}

/* BGI 的主要畫字路徑：引擎自己用 932 轉成 UTF-16 再 TextOutW，這裡只做借字反查 */
static BOOL WINAPI h_TextOutW(HDC dc, int x, int y, LPCWSTR s, int n)
{
    WCHAR one, *w;
    BOOL r;
    if (!g_charmap || !s || n <= 0) return TextOutW(dc, x, y, s, n);
    if (n == 1) { one = g_charmap[s[0]] ? g_charmap[s[0]] : s[0]; return TextOutW(dc, x, y, &one, 1); }
    w = xalloc(n * sizeof(WCHAR));
    if (!w) return TextOutW(dc, x, y, s, n);
    CopyMemory(w, s, n * sizeof(WCHAR));
    apply_charmap(w, n);
    r = TextOutW(dc, x, y, w, n);
    xfree(w);
    return r;
}

static BOOL WINAPI h_ExtTextOutA(HDC dc, int x, int y, UINT o, const RECT *rc, LPCSTR s, UINT n, const INT *dx)
{
    int wn, i, k = 0, step = (o & ETO_PDY) ? 2 : 1;
    WCHAR *w;
    INT *wdx = NULL;
    BOOL r;
    if ((o & ETO_GLYPH_INDEX) || !s) return ExtTextOutA(dc, x, y, o, rc, s, n, dx);
    w = text_w(s, n, &wn);
    if (!w) return ExtTextOutA(dc, x, y, o, rc, s, n, dx);
    if (dx) {
        /* A 版的間距是每個位元組一項，W 版是每個字一項：雙位元組字把兩項相加 */
        wdx = xalloc((wn + 1) * step * sizeof(INT));
        for (i = 0; wdx && i < (int)n && k < wn; k++) {
            int len = (IsDBCSLeadByteEx(g_cp, (BYTE)s[i]) && i + 1 < (int)n) ? 2 : 1;
            int j, m;
            for (m = 0; m < step; m++) {
                wdx[k * step + m] = 0;
                for (j = 0; j < len; j++) wdx[k * step + m] += dx[(i + j) * step + m];
            }
            i += len;
        }
        if (wdx && k != wn) { xfree(wdx); wdx = NULL; }
    }
    r = ExtTextOutW(dc, x, y, o, rc, w, wn, wdx);
    xfree(wdx);
    xfree(w);
    return r;
}

static int WINAPI h_DrawTextA(HDC dc, LPCSTR s, int n, LPRECT rc, UINT fmt)
{
    int wn, r;
    WCHAR *w = ui_w(s, n, &wn);
    if (!w) return DrawTextA(dc, s, n, rc, fmt);
    apply_charmap(w, wn);
    /* shortcut: 不支援 DT_MODIFYSTRING 回寫，遇到需要回寫的遊戲再補 */
    r = DrawTextW(dc, w, wn, rc, fmt & ~DT_MODIFYSTRING);
    xfree(w);
    return r;
}

static BOOL WINAPI h_GetTextExtentPoint32A(HDC dc, LPCSTR s, int n, LPSIZE sz)
{
    int wn;
    WCHAR *w = text_w(s, n, &wn);
    BOOL r = w ? GetTextExtentPoint32W(dc, w, wn, sz) : GetTextExtentPoint32A(dc, s, n, sz);
    xfree(w);
    return r;
}

static BOOL WINAPI h_GetTextExtentPointA(HDC dc, LPCSTR s, int n, LPSIZE sz)
{
    int wn;
    WCHAR *w = text_w(s, n, &wn);
    BOOL r = w ? GetTextExtentPointW(dc, w, wn, sz) : GetTextExtentPointA(dc, s, n, sz);
    xfree(w);
    return r;
}

static DWORD WINAPI h_GetGlyphOutlineA(HDC dc, UINT ch, UINT fmt, LPGLYPHMETRICS gm, DWORD cb, LPVOID buf,
                                      const MAT2 *mat)
{
    char b[2];
    WCHAR w = 0;
    int n;
    if (fmt & GGO_GLYPH_INDEX) return GetGlyphOutlineA(dc, ch, fmt, gm, cb, buf, mat);
    if (ch > 0xFF) { b[0] = (char)(ch >> 8); b[1] = (char)ch; n = 2; }
    else { b[0] = (char)ch; n = 1; }
    if (MultiByteToWideChar(g_cp, 0, b, n, &w, 1) != 1) return GetGlyphOutlineA(dc, ch, fmt, gm, cb, buf, mat);
    apply_charmap(&w, 1);
    return GetGlyphOutlineW(dc, w, fmt, gm, cb, buf, mat);
}

/* ---------- 接管表與 IAT 改寫 ---------- */

static FARPROC WINAPI h_GetProcAddress(HMODULE m, LPCSTR name);

#define H(dll, fn, hook) { dll, #fn, (void *)hook, NULL }
/* 下拉選單（Majiro 設定畫面的字型清單）：字串照 codepage 轉成 W 版送，取回時再轉回，選單顯示與遊戲拿回的名稱都對 */
static BOOL cb_strings(HWND h)
{
    WCHAR cls[16];
    LONG st;
    if (!GetClassNameW(h, cls, 16) || lstrcmpiW(cls, L"ComboBox")) return FALSE;
    st = GetWindowLongW(h, GWL_STYLE);
    if ((st & (CBS_OWNERDRAWFIXED | CBS_OWNERDRAWVARIABLE)) && !(st & CBS_HASSTRINGS)) return FALSE;  /* lParam 是項目資料 */
    if (!IsWindowUnicode(h)) {
        /* ANSI 視窗建的選單以系統 ACP 存字串，日文送不進去：用 W 版重設同一個視窗程序，改成 Unicode 視窗（選單與清單都改） */
        COMBOBOXINFO ci;
        ci.cbSize = sizeof ci;
        SetWindowLongPtrW(h, GWLP_WNDPROC, GetWindowLongPtrW(h, GWLP_WNDPROC));
        if (GetComboBoxInfo(h, &ci) && ci.hwndList && !IsWindowUnicode(ci.hwndList))
            SetWindowLongPtrW(ci.hwndList, GWLP_WNDPROC, GetWindowLongPtrW(ci.hwndList, GWLP_WNDPROC));
        logw(L"combobox unicode: %d", IsWindowUnicode(h));
    }
    return TRUE;
}

static LRESULT WINAPI h_SendMessageA(HWND h, UINT m, WPARAM wp, LPARAM lp)
{
    switch (m) {
    case CB_ADDSTRING: case CB_INSERTSTRING: case CB_FINDSTRING: case CB_FINDSTRINGEXACT: case CB_SELECTSTRING:
        if (lp && cb_strings(h)) {
            WCHAR *w = ui_w((LPCSTR)lp, -1, NULL);
            LRESULT r = w ? SendMessageW(h, m, wp, (LPARAM)w) : CB_ERR;
            xfree(w);
            return r;
        }
        break;
    case CB_GETLBTEXT: case CB_GETLBTEXTLEN:
        if (cb_strings(h)) {
            LRESULT n = SendMessageW(h, CB_GETLBTEXTLEN, wp, 0), r;
            WCHAR *w;
            if (n == CB_ERR) return CB_ERR;
            w = xalloc((n + 1) * sizeof(WCHAR));
            if (!w) return CB_ERR;
            SendMessageW(h, CB_GETLBTEXT, wp, (LPARAM)w);
            w[n] = 0;
            /* 遊戲的緩衝區依 A 版長度配置；轉換後的長度就是 A 版長度 */
            r = WideCharToMultiByte(g_cp, 0, w, -1, m == CB_GETLBTEXT ? (LPSTR)lp : NULL,
                                    m == CB_GETLBTEXT && lp ? (int)(n * 2 + 1) : 0, NULL, NULL);
            xfree(w);
            return r ? r - 1 : (m == CB_GETLBTEXT ? CB_ERR : 0);
        }
        break;
    }
    return SendMessageA(h, m, wp, lp);
}

static LRESULT WINAPI h_SendDlgItemMessageA(HWND d, int id, UINT m, WPARAM wp, LPARAM lp)
{
    HWND h = GetDlgItem(d, id);
    return h ? h_SendMessageA(h, m, wp, lp) : 0;
}

static struct hook {
    const char *dll, *name;
    void *hook;
    void *real;
} HOOKS[] = {
    H("kernel32.dll", GetACP, h_GetACP),
    H("kernel32.dll", GetOEMCP, h_GetOEMCP),
    H("kernel32.dll", GetCPInfo, h_GetCPInfo),
    H("kernel32.dll", IsDBCSLeadByte, h_IsDBCSLeadByte),
    H("kernel32.dll", MultiByteToWideChar, h_MultiByteToWideChar),
    H("kernel32.dll", WideCharToMultiByte, h_WideCharToMultiByte),
    H("kernel32.dll", GetSystemDefaultLangID, h_GetLangID),
    H("kernel32.dll", GetUserDefaultLangID, h_GetLangID),
    H("kernel32.dll", GetSystemDefaultLCID, h_GetLCID),
    H("kernel32.dll", GetUserDefaultLCID, h_GetLCID),
    H("kernel32.dll", GetThreadLocale, h_GetLCID),
    H("kernel32.dll", GetLocaleInfoA, h_GetLocaleInfoA),
    H("kernel32.dll", CreateFileA, h_CreateFileA),
    H("kernel32.dll", CreateFileW, h_CreateFileW),
    H("kernel32.dll", FindFirstFileW, h_FindFirstFileW),
    H("kernel32.dll", GetFileAttributesW, h_GetFileAttributesW),
    H("kernel32.dll", FindFirstFileA, h_FindFirstFileA),
    H("kernel32.dll", FindNextFileA, h_FindNextFileA),
    H("kernel32.dll", GetFileAttributesA, h_GetFileAttributesA),
    H("kernel32.dll", CreateDirectoryA, h_CreateDirectoryA),
    H("kernel32.dll", DeleteFileA, h_DeleteFileA),
    H("kernel32.dll", SetFileAttributesA, h_SetFileAttributesA),
    H("kernel32.dll", MoveFileA, h_MoveFileA),
    H("kernel32.dll", CopyFileA, h_CopyFileA),
    H("kernel32.dll", SetCurrentDirectoryA, h_SetCurrentDirectoryA),
    H("kernel32.dll", GetCurrentDirectoryA, h_GetCurrentDirectoryA),
    H("kernel32.dll", GetModuleFileNameA, h_GetModuleFileNameA),
    H("kernel32.dll", GetFullPathNameA, h_GetFullPathNameA),
    H("kernel32.dll", LoadLibraryA, h_LoadLibraryA),
    H("kernel32.dll", LoadLibraryExA, h_LoadLibraryExA),
    H("kernel32.dll", LoadLibraryW, h_LoadLibraryW),
    H("kernel32.dll", LoadLibraryExW, h_LoadLibraryExW),
    H("kernel32.dll", GetProcAddress, h_GetProcAddress),
    H("user32.dll", CharNextA, h_CharNextA),
    H("user32.dll", CreateWindowExA, h_CreateWindowExA),
    H("user32.dll", SetWindowTextA, h_SetWindowTextA),
    H("user32.dll", SetDlgItemTextA, h_SetDlgItemTextA),
    H("user32.dll", MessageBoxA, h_MessageBoxA),
    H("user32.dll", InsertMenuItemA, h_InsertMenuItemA),
    H("user32.dll", SetMenuItemInfoA, h_SetMenuItemInfoA),
    H("user32.dll", InsertMenuA, h_InsertMenuA),
    H("user32.dll", DrawTextA, h_DrawTextA),
    H("gdi32.dll", CreateFontA, h_CreateFontA),
    H("gdi32.dll", CreateFontIndirectA, h_CreateFontIndirectA),
    H("gdi32.dll", AddFontResourceA, h_AddFontResourceA),
    H("gdi32.dll", RemoveFontResourceA, h_RemoveFontResourceA),
    H("gdi32.dll", EnumFontFamiliesExA, h_EnumFontFamiliesExA),
    H("gdi32.dll", EnumFontsA, h_EnumFontsA),
    H("gdi32.dll", EnumFontFamiliesA, h_EnumFontFamiliesA),
    H("user32.dll", SendMessageA, h_SendMessageA),
    H("user32.dll", SendDlgItemMessageA, h_SendDlgItemMessageA),
    H("gdi32.dll", TextOutA, h_TextOutA),
    H("gdi32.dll", TextOutW, h_TextOutW),
    H("gdi32.dll", ExtTextOutA, h_ExtTextOutA),
    H("gdi32.dll", GetTextExtentPoint32A, h_GetTextExtentPoint32A),
    H("gdi32.dll", GetTextExtentPointA, h_GetTextExtentPointA),
    H("gdi32.dll", GetGlyphOutlineA, h_GetGlyphOutlineA),
};
#define NHOOKS (sizeof HOOKS / sizeof HOOKS[0])

static struct hook *find_hook(const char *name)
{
    unsigned i;
    for (i = 0; i < NHOOKS; i++)
        if (HOOKS[i].hook && !lstrcmpA(HOOKS[i].name, name)) return &HOOKS[i];
    return NULL;
}

static FARPROC WINAPI h_GetProcAddress(HMODULE m, LPCSTR name)
{
    FARPROC p = GetProcAddress(m, name);
    unsigned i;
    if (!p || !HIWORD(name)) return p;
    for (i = 0; i < NHOOKS; i++)  /* 只換掉真的系統函式，同名的遊戲自家函式不動 */
        if (HOOKS[i].hook && HOOKS[i].real == (void *)p && !lstrcmpA(HOOKS[i].name, name)) return (FARPROC)HOOKS[i].hook;
    return p;
}

static void put(void **slot, void *val)
{
    DWORD old;
    if (*slot == val) return;
    if (VirtualProtect(slot, sizeof(void *), PAGE_READWRITE, &old)) {
        *slot = val;
        VirtualProtect(slot, sizeof(void *), old, &old);
    }
}

static int patch_module(HMODULE m)
{
    BYTE *base = (BYTE *)m;
    IMAGE_NT_HEADERS *nt;
    IMAGE_DATA_DIRECTORY *dd;
    IMAGE_IMPORT_DESCRIPTOR *imp;
    int count = 0;
    if (((IMAGE_DOS_HEADER *)base)->e_magic != IMAGE_DOS_SIGNATURE) return 0;
    nt = (IMAGE_NT_HEADERS *)(base + ((IMAGE_DOS_HEADER *)base)->e_lfanew);
    dd = &nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!dd->VirtualAddress) return 0;
    for (imp = (IMAGE_IMPORT_DESCRIPTOR *)(base + dd->VirtualAddress); imp->Name; imp++) {
        IMAGE_THUNK_DATA *ft = (IMAGE_THUNK_DATA *)(base + imp->FirstThunk);
        IMAGE_THUNK_DATA *oft = imp->OriginalFirstThunk ? (IMAGE_THUNK_DATA *)(base + imp->OriginalFirstThunk) : NULL;
        for (; ft->u1.Function; ft++) {
            struct hook *h = NULL;
            if (oft) {  /* 有名稱表就依名稱比對 */
                if (!IMAGE_SNAP_BY_ORDINAL(oft->u1.Ordinal))
                    h = find_hook((const char *)((IMAGE_IMPORT_BY_NAME *)(base + oft->u1.AddressOfData))->Name);
                oft++;
            } else {    /* 舊 Borland/Delphi 程式只有位址表：依已解析的位址比對 */
                unsigned i;
                for (i = 0; i < NHOOKS && !h; i++)
                    if (HOOKS[i].hook && HOOKS[i].real && (void *)ft->u1.Function == HOOKS[i].real) h = &HOOKS[i];
            }
            if (h) { put((void **)&ft->u1.Function, h->hook); count++; }
        }
    }
    {
        WCHAR p[MAX_PATH];
        GetModuleFileNameW(m, p, MAX_PATH);
        logw(L"patched %s: %d", p, count);
    }
    return count;
}

/* [locale] skip=GetACP,GetThreadLocale：依引擎關掉不該接管的函式（例如 QLIE 的 Delphi RTL 依 ACP 切字） */
static void disable_hooks(void)
{
    WCHAR list[1024], *p, *q;
    char name[64];
    unsigned i;
    GetPrivateProfileStringW(L"locale", L"skip", L"", list, 1024, g_ini);
    for (p = list; *p; p = q) {
        for (q = p; *q && *q != L','; q++) {}
        if (*q) *q++ = 0;
        while (*p == L' ') p++;
        WideCharToMultiByte(CP_ACP, 0, p, -1, name, sizeof name, NULL, NULL);
        for (i = 0; i < NHOOKS; i++)
            if (!lstrcmpiA(HOOKS[i].name, name)) { HOOKS[i].hook = NULL; logw(L"skip %s", p); }
    }
    /* W 版開檔接管預設關閉：一般遊戲走 A 版，W 版多半是系統元件自己在用 */
    if (!GetPrivateProfileIntW(L"locale", L"redirect_w", 0, g_ini))
        for (i = 0; i < NHOOKS; i++)
            if (HOOKS[i].hook == (void *)h_CreateFileW || HOOKS[i].hook == (void *)h_FindFirstFileW ||
                HOOKS[i].hook == (void *)h_GetFileAttributesW)
                HOOKS[i].hook = NULL;
    g_memo_on = GetPrivateProfileIntW(L"locale", L"remember_w2a", 0, g_ini);
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID res)
{
    unsigned i;
    (void)res;
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    g_self = inst;
    DisableThreadLibraryCalls(inst);
    InitializeCriticalSection(&g_memo_cs);
    for (i = 0; i < NHOOKS; i++)
        HOOKS[i].real = (void *)GetProcAddress(GetModuleHandleA(HOOKS[i].dll), HOOKS[i].name);
    load_config();
    disable_hooks();
    patch_module(GetModuleHandleW(NULL));
    return TRUE;
}
