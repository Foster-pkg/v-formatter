/*
 * VFormatter.exe: the executable of a V-Formatter version folder.
 *
 * It runs python\python3.dll of its own folder in this process as
 * "python -m vformatter <arguments>", so the process is VFormatter.exe, with the
 * application's icon and version and without a console. It has no logic of its own:
 * in the root of an installation vformatter first hands over to the active version
 * (vformatter.updates.mode.start_active_version). python3.dll is the stable ABI, so the
 * same program starts whatever Python the folder ships.
 *
 * It speaks only when the folder's Python cannot start, in the language the application
 * would pick (docs/I18N.md): the environment variable app.i18n__language (ru_RU, en_US),
 * else Russian for a Russian Windows display language and English for any other. The
 * texts are the "launcher" sections of the catalogs in src/vformatter/locales, turned
 * into messages.h by the build. The root of an installation keeps its VFormatter.exe
 * forever: keep this rule and the name of the variable.
 *
 * Built by scripts/build_launcher.py (zig cc from uv.lock).
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <wchar.h>

#include "messages.h"

#define TITLE L"V-Formatter"
#define PATH_CHARS 32768
#define TEXT_CHARS (PATH_CHARS + 1024)
#define REASON_CHARS 512
#define LANGUAGE_CHARS 16
#define LANGUAGE_VARIABLE L"app.i18n__language"
#define RUNTIME_DIR L"python"
#define PYTHON_DLL L"\\python3.dll"

typedef int(__cdecl *py_main_fn)(int argc, wchar_t **argv);

static wchar_t exe_path[PATH_CHARS];
static wchar_t runtime_dir[PATH_CHARS];
static wchar_t python_dll[PATH_CHARS];

static enum ui_language ui_language(void)
{
    wchar_t value[LANGUAGE_CHARS];
    DWORD length = GetEnvironmentVariableW(LANGUAGE_VARIABLE, value, LANGUAGE_CHARS);

    if (length > 0 && length < LANGUAGE_CHARS)
        for (int lang = 0; lang < UI_COUNT; lang++)
            if (_wcsicmp(value, UI_LANGUAGE_NAMES[lang]) == 0)
                return (enum ui_language)lang;

    if (PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_RUSSIAN)
        return UI_RU_RU;
    return UI_EN_US;
}

/* Windows' own text for error: in lang if Windows has it, else in its default language;
 * empty if it has none. */
static void windows_reason(DWORD error, enum ui_language lang, wchar_t *reason)
{
    DWORD flags = FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS;
    LANGID wanted = lang == UI_RU_RU ? MAKELANGID(LANG_RUSSIAN, SUBLANG_RUSSIAN_RUSSIA)
                                     : MAKELANGID(LANG_ENGLISH, SUBLANG_ENGLISH_US);

    DWORD length = FormatMessageW(flags, NULL, error, wanted, reason, REASON_CHARS, NULL);
    if (length == 0)
        length = FormatMessageW(flags, NULL, error, 0, reason, REASON_CHARS, NULL);
    while (length > 0 && (reason[length - 1] == L'\n' || reason[length - 1] == L'\r' ||
                          reason[length - 1] == L' '))
        length--;
    reason[length] = L'\0';
}

/* A message box instead of a console: there is none. Returns the exit code.
 * with_error: the last Windows error explains the failure, show it. */
static int fail(enum message message, const wchar_t *path, BOOL with_error)
{
    static wchar_t text[TEXT_CHARS];
    static wchar_t reason[REASON_CHARS];
    DWORD error = with_error ? GetLastError() : 0; /* before any other call changes it */
    enum ui_language lang = ui_language();

    _snwprintf(text, TEXT_CHARS - 1, L"%ls%ls%ls", MESSAGES[lang][message],
               path[0] ? L"\n" : L"", path);
    text[TEXT_CHARS - 1] = L'\0';

    if (error != 0) {
        size_t used = wcslen(text);
        windows_reason(error, lang, reason);
        if (reason[0])
            _snwprintf(text + used, TEXT_CHARS - 1 - used, L"\n\n%ls %lu: %ls",
                       MESSAGES[lang][MSG_WINDOWS_ERROR], error, reason);
        else
            _snwprintf(text + used, TEXT_CHARS - 1 - used, L"\n\n%ls %lu.",
                       MESSAGES[lang][MSG_WINDOWS_ERROR], error);
        text[TEXT_CHARS - 1] = L'\0';
    }

    MessageBoxW(NULL, text, TITLE, MB_ICONERROR | MB_OK);
    return 1;
}

static int append(wchar_t *buffer, const wchar_t *tail)
{
    size_t used = wcslen(buffer);
    size_t extra = wcslen(tail);

    if (used + extra >= PATH_CHARS)
        return 0;
    wmemcpy(buffer + used, tail, extra + 1);
    return 1;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR command_line, int show)
{
    (void)instance;
    (void)previous;
    (void)command_line;
    (void)show;

    DWORD length = GetModuleFileNameW(NULL, exe_path, PATH_CHARS);
    if (length == 0 || length >= PATH_CHARS)
        return fail(MSG_NO_EXE_PATH, L"", TRUE);

    /* <folder>\python and <folder>\python\python3.dll */
    wmemcpy(runtime_dir, exe_path, length + 1);
    wchar_t *name = wcsrchr(runtime_dir, L'\\');
    if (name == NULL)
        return fail(MSG_BAD_EXE_PATH, exe_path, FALSE);
    name[1] = L'\0';
    if (!append(runtime_dir, RUNTIME_DIR))
        return fail(MSG_PATH_TOO_LONG, exe_path, FALSE);
    wmemcpy(python_dll, runtime_dir, wcslen(runtime_dir) + 1);
    if (!append(python_dll, PYTHON_DLL))
        return fail(MSG_PATH_TOO_LONG, exe_path, FALSE);

    /* python3.dll forwards to python3XY.dll: it and the C runtime next to it load from
     * the folder's python\, as for python\pythonw.exe. */
    SetDllDirectoryW(runtime_dir);
    HMODULE python = LoadLibraryExW(python_dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (python == NULL)
        return fail(MSG_NO_PYTHON, python_dll, TRUE);

    py_main_fn py_main = (py_main_fn)(void *)GetProcAddress(python, "Py_Main");
    if (py_main == NULL)
        return fail(MSG_NO_PY_MAIN, python_dll, TRUE);

    int count = 0;
    wchar_t **given = CommandLineToArgvW(GetCommandLineW(), &count);
    if (given == NULL)
        return fail(MSG_BAD_COMMAND_LINE, GetCommandLineW(), TRUE);

    /* VFormatter.exe -m vformatter <the arguments, without the program name> */
    wchar_t **argv = HeapAlloc(GetProcessHeap(), 0, ((size_t)count + 3) * sizeof *argv);
    if (argv == NULL)
        return fail(MSG_NO_MEMORY, L"", FALSE);

    int argc = 0;
    argv[argc++] = exe_path;
    argv[argc++] = L"-m";
    argv[argc++] = L"vformatter";
    for (int i = 1; i < count; i++)
        argv[argc++] = given[i];
    argv[argc] = NULL;

    return py_main(argc, argv);
}
