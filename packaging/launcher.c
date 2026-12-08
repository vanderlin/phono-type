/* Sayo.app main executable: embeds Python and runs sayo.app in-process,
 * so macOS sees one real app (its own name, icon, Dock tile and permissions).
 *
 * Two builds:
 *   default    (build_app.sh)  uses the project's uv venv by absolute path.
 *   -DBUNDLED  (build_mas.sh)  self-contained: Python, site-packages and the app live
 *                              inside the bundle, found relative to this executable.
 *              -DINTERPRETER_ONLY additionally makes it a plain python (the
 *              Contents/Helpers/sayo-python helper used as sys.executable). */
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#ifndef BUNDLED
#ifndef PROJECT_DIR
#error PROJECT_DIR must be defined
#endif
#ifndef PYTHON_HOME
#error PYTHON_HOME must be defined
#endif
#ifndef SITE_PACKAGES
#error SITE_PACKAGES must be defined
#endif
#endif

static void open_log(void) {
    /* In the App Sandbox HOME is the app's container, so this stays inside it. */
    const char *home = getenv("HOME");
    char logdir[1024], logpath[1100];
    snprintf(logdir, sizeof logdir, "%s/Library/Logs/Sayo", home ? home : "/tmp");
    mkdir(logdir, 0755);
    snprintf(logpath, sizeof logpath, "%s/sayo.log", logdir);
    if (!isatty(STDOUT_FILENO)) {
        freopen(logpath, "a", stdout);
        freopen(logpath, "a", stderr);
        setvbuf(stdout, NULL, _IOLBF, 0);
        setvbuf(stderr, NULL, _IOLBF, 0);
    }
}

/* Safeguard 1: when something runs this binary as a Python interpreter
 * (e.g. multiprocessing helpers: "Sayo -B -c ..."), behave exactly like
 * python and never start another copy of the app. */
static int wants_interpreter(int argc, char **argv) {
    for (int i = 1; i < argc; i++)
        if (argv[i][0] == '-' && strcmp(argv[i], "--background") != 0
                && strncmp(argv[i], "-psn_", 5) != 0)
            return 1;
    return 0;
}

static int run_app(int argc, char **argv, const char *code) {
    /* argv for Python: exe -c code <user args...> (drop macOS -psn_ args) */
    char **pargv = calloc(argc + 4, sizeof(char *));
    int n = 0;
    pargv[n++] = argv[0];
    pargv[n++] = "-c";
    pargv[n++] = (char *)code;
    for (int i = 1; i < argc; i++)
        if (strncmp(argv[i], "-psn_", 5) != 0) pargv[n++] = argv[i];
    return Py_BytesMain(n, pargv);
}

#ifdef BUNDLED

int main(int argc, char **argv) {
    char exe[PATH_MAX], real[PATH_MAX];
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0 || !realpath(exe, real)) {
        fprintf(stderr, "sayo: cannot locate executable\n");
        return 1;
    }
    /* .../Sayo.app/Contents/{MacOS,Helpers}/<exe> -> .../Sayo.app */
    char bundle[PATH_MAX];
    strcpy(bundle, real);
    for (int i = 0; i < 3; i++) { char *s = strrchr(bundle, '/'); if (s) *s = 0; }

    char home[PATH_MAX], app[PATH_MAX], helper[PATH_MAX], apple[PATH_MAX];
    snprintf(home, sizeof home, "%s/Contents/Resources/python", bundle);
    snprintf(app, sizeof app, "%s/Contents/Resources/app", bundle);
    snprintf(helper, sizeof helper, "%s/Contents/Helpers/sayo-python", bundle);
    snprintf(apple, sizeof apple, "%s/Contents/Helpers/sayo-apple", bundle);

    setenv("PYTHONHOME", home, 1);   /* site-packages is home/lib/python3.x/site-packages */
    setenv("PYTHONPATH", app, 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);  /* the bundle is read-only and sealed */
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("SAYO_BUNDLE", bundle, 1);
    setenv("SAYO_PYTHON", helper, 1);  /* safeguard 2: sys.executable for children */
    setenv("SAYO_MAS", "1", 1);
    /* Models live in the container's Application Support (HOME is the container).
     * Set here, before any import, so huggingface_hub always sees it. */
    const char *h = getenv("HOME");
    if (h) {
        char models[PATH_MAX];
        snprintf(models, sizeof models, "%s/Library/Application Support/Sayo/models", h);
        setenv("HF_HOME", models, 0);
    }
    setenv("HF_HUB_DISABLE_TELEMETRY", "1", 1);
    setenv("SAYO_APPLE_HELPER", apple, 1);  /* precompiled: the sandbox can't run swiftc */
#ifdef BUNDLE_ID
    setenv("SAYO_BUNDLE_ID", BUNDLE_ID, 1);
#endif
#ifdef DISPLAY_NAME
    setenv("SAYO_DISPLAY_NAME", DISPLAY_NAME, 1);
#endif

#ifdef INTERPRETER_ONLY
    return Py_BytesMain(argc, argv);
#else
    if (wants_interpreter(argc, argv))
        return Py_BytesMain(argc, argv);
    open_log();
    setenv("PYTHONUNBUFFERED", "1", 1);
    return run_app(argc, argv,
        "import runpy\n"
        "runpy.run_module('sayo.app', run_name='__main__')\n");
#endif
}

#else  /* development build against the project's venv */

int main(int argc, char **argv) {
    open_log();

    char bundle[2048] = {0};
    if (realpath(argv[0], bundle)) {               /* .../Sayo.app/Contents/MacOS/Sayo */
        for (int i = 0; i < 3; i++) { char *s = strrchr(bundle, '/'); if (s) *s = 0; }
        setenv("SAYO_BUNDLE", bundle, 1);
    }
    setenv("PYTHONHOME", PYTHON_HOME, 1);

    if (wants_interpreter(argc, argv)) {
        setenv("PYTHONPATH", SITE_PACKAGES ":" PROJECT_DIR, 1);
        return Py_BytesMain(argc, argv);
    }
    setenv("PYTHONUNBUFFERED", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);

    return run_app(argc, argv,
        "import site, sys, multiprocessing\n"
        "sys.executable = '" PROJECT_DIR "/.venv/bin/python'\n"
        "multiprocessing.set_executable(sys.executable)\n"
        "site.addsitedir(" "'" SITE_PACKAGES "'" ")\n"
        "sys.path.insert(0, " "'" PROJECT_DIR "'" ")\n"
        "import runpy\n"
        "runpy.run_module('sayo.app', run_name='__main__')\n");
}

#endif
