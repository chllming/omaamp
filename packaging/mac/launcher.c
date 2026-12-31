/* Omaamp.app's executable: points everything at the bundle, then becomes Python running `-m omaamp`.
 *
 * It loads Python into this process instead of starting another program, so macOS sees one app: the right
 * name in the menu bar, the right icon in the Dock, and permissions asked for and kept as "Omaamp".
 */
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char resources[PATH_MAX];

static char *in_bundle(const char *rest) {
    char *path = NULL;
    if (asprintf(&path, "%s/%s", resources, rest) < 0) abort();
    return path;
}

static void point(const char *name, const char *rest) {
    char *path = in_bundle(rest);
    setenv(name, path, 1);
    free(path);
}

int main(int argc, char **argv) {
    char raw[PATH_MAX], self[PATH_MAX];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) != 0 || !realpath(raw, self)) {
        fprintf(stderr, "omaamp: cannot find its own files\n");
        return 1;
    }
    char *cut = strstr(self, "/MacOS/Omaamp");
    if (!cut || snprintf(resources, sizeof resources, "%.*s/Resources", (int)(cut - self), self) >= (int)sizeof resources) {
        fprintf(stderr, "omaamp: must run from inside Omaamp.app\n");
        return 1;
    }

    point("PYTHONHOME", "runtime");
    point("PYTHONPATH", "app");
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1); /* writing into the bundle would break its signature */
    point("OMAAMP_PYTHON", "runtime/bin/python3.13");
    point("OMAAMP_SHARE", "share");
    point("OMAAMP_LIBEXEC", "share");
    point("OMAAMP_VENDOR", "vendor");
    point("OMAAMP_FONTS", "fonts");
    point("OMAAMP_AUDIO", "../MacOS/omaamp-audio");
    point("GI_TYPELIB_PATH", "runtime/lib/girepository-1.0");
    point("GSETTINGS_SCHEMA_DIR", "runtime/share/glib-2.0/schemas");
    point("XDG_DATA_DIRS", "runtime/share");
    point("GIO_MODULE_DIR", "runtime/lib/gio/modules");
    point("FONTCONFIG_FILE", "runtime/etc/fonts/fonts.conf");
    point("SSL_CERT_FILE", "runtime/ssl/cacert.pem");
    unsetenv("DYLD_LIBRARY_PATH");

    char *lib = in_bundle("runtime/lib/libpython3.13.dylib");
    void *python = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
    int (*run)(int, char **) = python ? (int (*)(int, char **))dlsym(python, "Py_BytesMain") : NULL;
    if (!run) {
        fprintf(stderr, "omaamp: %s\n", dlerror());
        return 1;
    }

    char **args = calloc((size_t)argc + 8, sizeof *args);
    int n = 0;
    args[n++] = argv[0];
    args[n++] = "-W";
    args[n++] = "ignore";
    args[n++] = "-P";
    args[n++] = "-m";
    args[n++] = "omaamp";
    for (int i = 1; i < argc; i++)
        if (strncmp(argv[i], "-psn_", 5) != 0) /* what older launches add */
            args[n++] = argv[i];
    return run(n, args);
}
