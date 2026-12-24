#include "Helper.h"

#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <stdexcept>

#include <fcntl.h>
#include <gio/gio.h>
#include <gio/gunixoutputstream.h>
#include <unistd.h>

namespace drover {

namespace {

constexpr char kUnavailable[] = "Desktop control could not start. Reinstall DroverHand.";
constexpr char kClosed[] = "Desktop control stopped. Try again.";
constexpr guint kCloseSeconds = 5;
// client/desktop/helper.py ends with this when another program already controls this computer.
constexpr int kBusy = 3;

} // namespace

struct DesktopHelper::Run {
    Object<GSubprocess> process;
    Object<GDataInputStream> lines;
    /// The input of the program, or -1 after the end.
    int input = -1;
    /// Nothing once the owner is gone.
    Receive receive;

    ~Run() {
        if (input >= 0) ::close(input);
    }

    void close() {
        if (input >= 0) ::close(input);
        input = -1;
    }

    /// The program and what it started, but not the commands of a bot. Those are in groups of their
    /// own, and the program's own watcher ends them.
    void kill() const {
        const char *id = g_subprocess_get_identifier(process.get());
        if (id) ::kill(-static_cast<pid_t>(std::strtol(id, nullptr, 10)), SIGKILL);
    }

    static void read(const std::shared_ptr<Run> &run) {
        g_data_input_stream_read_line_async(run->lines.get(), G_PRIORITY_DEFAULT, nullptr, &Run::haveLine, new std::shared_ptr<Run>(run));
    }

    static void haveLine(GObject *, GAsyncResult *result, gpointer data) {
        const std::unique_ptr<std::shared_ptr<Run>> run(static_cast<std::shared_ptr<Run> *>(data));
        const Text line(g_data_input_stream_read_line_finish((*run)->lines.get(), result, nullptr, nullptr));
        if (line) {
            if ((*run)->receive) (*run)->receive(line.get());
            return read(*run);
        }
        (*run)->close();
        stopLater(*run);
        g_subprocess_wait_async((*run)->process.get(), nullptr, &Run::ended, new std::shared_ptr<Run>(*run));
    }

    static void ended(GObject *process, GAsyncResult *result, gpointer data) {
        const std::unique_ptr<std::shared_ptr<Run>> run(static_cast<std::shared_ptr<Run> *>(data));
        g_subprocess_wait_finish(G_SUBPROCESS(process), result, nullptr);
        const bool busy = g_subprocess_get_if_exited(G_SUBPROCESS(process)) && g_subprocess_get_exit_status(G_SUBPROCESS(process)) == kBusy;
        if ((*run)->receive) (*run)->receive(busy ? "busy" : "");
    }

    /// For a program that ignores the end of its input.
    static void stopLater(const std::shared_ptr<Run> &run) {
        g_timeout_add_seconds_full(
            G_PRIORITY_DEFAULT, kCloseSeconds,
            [](gpointer data) -> gboolean {
                (*static_cast<std::shared_ptr<Run> *>(data))->kill();
                return G_SOURCE_REMOVE;
            },
            new std::shared_ptr<Run>(run), [](gpointer data) { delete static_cast<std::shared_ptr<Run> *>(data); });
    }
};

DesktopHelper::DesktopHelper(std::string program, std::string version, Receive receive)
    : program_(std::move(program)), version_(std::move(version)), receive_(std::move(receive)) {}

DesktopHelper::~DesktopHelper() {
    if (run_) run_->receive = nullptr;
    end();
}

void DesktopHelper::open() {
    if (run_) return;
    // A write to a program that just ended is an error, not a signal that ends this app.
    std::signal(SIGPIPE, SIG_IGN);
    const auto flags = static_cast<GSubprocessFlags>(G_SUBPROCESS_FLAGS_STDIN_PIPE | G_SUBPROCESS_FLAGS_STDOUT_PIPE | G_SUBPROCESS_FLAGS_STDERR_SILENCE);
    const Object<GSubprocessLauncher> launcher(g_subprocess_launcher_new(flags));
    // A group of its own, so that all of it can be ended.
    g_subprocess_launcher_set_child_setup(launcher.get(), [](gpointer) { setpgid(0, 0); }, nullptr, nullptr);
    auto run = std::make_shared<Run>();
    run->process.reset(g_subprocess_launcher_spawn(launcher.get(), nullptr, program_.c_str(), version_.c_str(), nullptr));
    if (!run->process) throw std::runtime_error(kUnavailable);
    // Its own copy, because the stream of GSubprocess closes only with the last reference to it. A
    // write to a program that hangs fails at once, because the window sends the commands.
    GOutputStream *input = g_subprocess_get_stdin_pipe(run->process.get());
    run->input = fcntl(g_unix_output_stream_get_fd(G_UNIX_OUTPUT_STREAM(input)), F_DUPFD_CLOEXEC, 3);
    g_output_stream_close(input, nullptr, nullptr);
    if (run->input < 0 || fcntl(run->input, F_SETFL, O_WRONLY | O_NONBLOCK)) {
        run->kill();
        throw std::runtime_error(kUnavailable);
    }
    run->lines.reset(g_data_input_stream_new(g_subprocess_get_stdout_pipe(run->process.get())));
    run->receive = [this](const std::string &line) {
        // The last line says that the program ended, so the next open starts another one.
        if (line.empty() || line == "busy") run_.reset();
        receive_(line);
    };
    run_ = run;
    Run::read(run);
}

void DesktopHelper::send(const std::string &line) {
    if (!run_ || run_->input < 0) throw std::runtime_error(kClosed);
    const std::string text = line + '\n';
    ssize_t size;
    while ((size = write(run_->input, text.data(), text.size())) < 0 && errno == EINTR) {}
    if (size == static_cast<ssize_t>(text.size())) return;
    // The pipe holds far more commands than a person can give, so this program no longer reads
    // them. It could not be told to stop either.
    end();
    throw std::runtime_error(kClosed);
}

void DesktopHelper::end() {
    if (!run_ || run_->input < 0) return;
    run_->close();
    Run::stopLater(run_);
}

} // namespace drover
