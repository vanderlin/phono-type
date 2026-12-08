/* Sayo.app main executable: embeds Python and runs sayo.app in-process,
 * so macOS sees one real app (its own name, icon, Dock tile and permissions). */
#include <Python.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#ifndef PROJECT_DIR
#error PROJECT_DIR must be defined
#endif
#ifndef PYTHON_HOME
#error PYTHON_HOME must be defined
#endif
#ifndef SITE_PACKAGES
#error SITE_PACKAGES must be defined
#endif

int main(int argc, char **argv) {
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

    char bundle[2048] = {0};
    if (realpath(argv[0], bundle)) {               /* .../Sayo.app/Contents/MacOS/Sayo */
        for (int i = 0; i < 3; i++) { char *s = strrchr(bundle, '/'); if (s) *s = 0; }
        setenv("SAYO_BUNDLE", bundle, 1);
    }
    setenv("PYTHONHOME", PYTHON_HOME, 1);

    /* Safeguard 1: when something runs this binary as a Python interpreter
     * (e.g. multiprocessing helpers: "Sayo -B -c ..."), behave exactly like
     * python and never start another copy of the app. */
    for (int i = 1; i < argc; i++) {
        if (argv[i][0] == '-' && strcmp(argv[i], "--background") != 0
                && strncmp(argv[i], "-psn_", 5) != 0) {
            setenv("PYTHONPATH", SITE_PACKAGES ":" PROJECT_DIR, 1);
            return Py_BytesMain(argc, argv);
        }
    }
    setenv("PYTHONUNBUFFERED", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);

    const char *code =
        "import site, sys, multiprocessing\n"
        "sys.executable = '" PROJECT_DIR "/.venv/bin/python'\n"
        "multiprocessing.set_executable(sys.executable)\n"
        "site.addsitedir(" "'" SITE_PACKAGES "'" ")\n"
        "sys.path.insert(0, " "'" PROJECT_DIR "'" ")\n"
        "import runpy\n"
        "runpy.run_module('sayo.app', run_name='__main__')\n";

    /* argv for Python: exe -I -c code <user args...> (drop macOS -psn_ args) */
    char **pargv = calloc(argc + 4, sizeof(char *));
    int n = 0;
    pargv[n++] = argv[0];
    pargv[n++] = "-c";
    pargv[n++] = (char *)code;
    for (int i = 1; i < argc; i++)
        if (strncmp(argv[i], "-psn_", 5) != 0) pargv[n++] = argv[i];
    return Py_BytesMain(n, pargv);
}
