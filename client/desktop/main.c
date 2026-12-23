// Runs helper.py on macOS and Linux with the Python bundled beside this program. DroverHand starts
// it with pipes. It also ends the commands of a helper that crashed, see watch. On macOS it is the
// shell of a bot's command too, see run_command.
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <errno.h>
#include <libgen.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifdef __APPLE__
#include <libproc.h>
#include <mach-o/dyld.h>
#include <spawn.h>
#include <sys/wait.h>
#endif

enum { kNotStarted = 126 };

#ifdef __APPLE__

extern char **environ;

// macOS charges a program's use of the screen, the keyboard and private folders to the app that
// started it. This call makes the new program answer for itself. Apple does not document it.
// Chromium, Firefox and LLDB use it in the same way.
extern int responsibility_spawnattrs_setdisclaim(posix_spawnattr_t *attributes, int disclaim)
    __attribute__((weak_import));

static int program_path(char *path) {
    char raw[PATH_MAX];
    uint32_t size = sizeof(raw);
    return _NSGetExecutablePath(raw, &size) == 0 && realpath(raw, path) != NULL;
}

static int fail(const char *reason) {
    fprintf(stderr, "DroverHand could not start this command: %s\n", reason);
    return kNotStarted;
}

// A person lets DroverHand record the screen and press keys. Without this step every command that
// a bot runs could do the same, with no question about which app. So a command never runs as part
// of DroverHand: this process first starts itself again without the app's permissions.
static int run_command(char **arguments) {
    char path[PATH_MAX];
    if (!program_path(path)) return fail("its path is unknown");
    if (!responsibility_spawnattrs_setdisclaim) return fail("macOS cannot separate it");
    posix_spawnattr_t attributes;
    if (posix_spawnattr_init(&attributes)) return fail("out of memory");
    if (posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETEXEC) ||
        responsibility_spawnattrs_setdisclaim(&attributes, 1)) {
        return fail("macOS could not separate it");
    }
    arguments[0] = "--separated";
    char *command[_POSIX_ARG_MAX / sizeof(char *)];
    size_t count = 0;
    command[count++] = path;
    for (char **argument = arguments; *argument; argument++) {
        if (count + 1 >= sizeof(command) / sizeof(*command)) return fail("too many arguments");
        command[count++] = *argument;
    }
    command[count] = NULL;
    // Replaces this process, so the process id and group that DroverHand ends stay the same.
    return fail(strerror(posix_spawn(NULL, path, NULL, &attributes, command, environ)));
}

// Stays as the parent, because macOS names this program when a command asks for a private folder.
static int run_separated(char **arguments) {
    pid_t child;
    const int error = posix_spawn(&child, arguments[0], NULL, NULL, arguments, environ);
    if (error) return fail(strerror(error));
    // The command's output ends when the command and what it started have closed it.
    for (int stream = 0; stream < 3; stream++) close(stream);
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno != EINTR) return kNotStarted;
    }
    if (WIFSIGNALED(status)) {
        signal(WTERMSIG(status), SIG_DFL);
        raise(WTERMSIG(status));
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : kNotStarted;
}

// When a process started, or 0. Its number can go to another program later, this time cannot.
static uint64_t start_of(pid_t process) {
    struct proc_bsdinfo info;
    const int size = proc_pidinfo(process, PROC_PIDTBSDINFO, 0, &info, sizeof(info));
    return size == sizeof(info) ? info.pbi_start_tvsec * 1000000 + info.pbi_start_tvusec : 0;
}

#else

static int program_path(char *path) {
    return realpath("/proc/self/exe", path) != NULL;
}

// When a process started, or 0. Its number can go to another program later, this time cannot.
static uint64_t start_of(pid_t process) {
    char name[32], text[1024];
    snprintf(name, sizeof(name), "/proc/%d/stat", (int)process);
    FILE *file = fopen(name, "r");
    if (!file) return 0;
    text[fread(text, 1, sizeof(text) - 1, file)] = '\0';
    fclose(file);
    // The second field is the name of the program in brackets, and it can hold any character. The
    // time is field 22, in ticks since the computer started.
    const char *place = strrchr(text, ')');
    for (int field = 2; place && field < 22; field++) place = strchr(place + 1, ' ');
    return place ? strtoull(place, NULL, 10) + 1 : 0;
}

#endif

typedef struct {
    pid_t leader;
    uint64_t start;
} Command;

// The helper ends its commands itself. It cannot when it crashes or when DroverHand ends it because
// it hangs, and then a bot's command would go on with nobody to stop it. So the helper writes the
// process id of each command to this process. Their pipe closes however the helper ends.
static int watch(void) {
    Command *commands = NULL;
    size_t count = 0;
    char line[32];
    while (fgets(line, sizeof(line), stdin)) {
        const pid_t leader = (pid_t)strtol(line, NULL, 10);
        if (leader <= 1) continue;
        size_t kept = 0;
        for (size_t index = 0; index < count; index++) {
            if (!killpg(commands[index].leader, 0) || errno != ESRCH) commands[kept++] = commands[index];
        }
        Command *larger = realloc(commands, (kept + 1) * sizeof(*commands));
        if (!larger) return kNotStarted;
        commands = larger;
        commands[kept] = (Command){leader, start_of(leader)};
        count = kept + 1;
    }
    for (size_t index = 0; index < count; index++) {
        const uint64_t now = start_of(commands[index].leader);
        // Without its leader, the group is what the command left running.
        if (!now || now == commands[index].start) killpg(commands[index].leader, SIGKILL);
    }
    free(commands);
    return 0;
}

static PyStatus configure(PyConfig *config, const char *folder, const char *path, int count, char **arguments) {
    char home[PATH_MAX], place[PATH_MAX];
    PyStatus status;
    config->write_bytecode = 0;
    config->parse_argv = 0;
    snprintf(home, sizeof(home), "%s/python", folder);
#define CHECK(call) \
    status = call;  \
    if (PyStatus_Exception(status)) return status
    CHECK(PyConfig_SetBytesArgv(config, count, arguments));
    CHECK(PyConfig_SetBytesString(config, &config->home, home));
    CHECK(PyConfig_SetBytesString(config, &config->executable, path));
    CHECK(PyConfig_SetString(config, &config->run_module, L"helper"));
    static const char *const places[] = {"python/lib/python3.13", "python/lib/python3.13/lib-dynload", "packages", "."};
    config->module_search_paths_set = 1;
    for (size_t index = 0; index < sizeof(places) / sizeof(*places); index++) {
        snprintf(place, sizeof(place), "%s/%s", folder, places[index]);
        wchar_t *wide = Py_DecodeLocale(place, NULL);
        if (!wide) return PyStatus_NoMemory();
        status = PyWideStringList_Append(&config->module_search_paths, wide);
        PyMem_RawFree(wide);
        if (PyStatus_Exception(status)) return status;
    }
#undef CHECK
    return status;
}

int main(int argc, char **argv) {
#ifdef __APPLE__
    if (argc > 2 && !strcmp(argv[1], "--command")) return run_command(argv + 1);
    if (argc > 2 && !strcmp(argv[1], "--separated")) return run_separated(argv + 2);
#endif
    if (argc == 2 && !strcmp(argv[1], "--watch")) return watch();
    char path[PATH_MAX], folder[PATH_MAX];
    if (!program_path(path)) return kNotStarted;
    snprintf(folder, sizeof(folder), "%s", path);
    PyPreConfig before;
    PyPreConfig_InitIsolatedConfig(&before);
    before.utf8_mode = 1;
    PyStatus status = Py_PreInitialize(&before);
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    status = configure(&config, dirname(folder), path, argc, argv);
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
    return Py_RunMain();
}
