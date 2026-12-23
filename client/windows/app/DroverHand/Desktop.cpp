#include "pch.h"
#include "Desktop.h"
#include "Storage.h"
#include "Text.h"
#include "Version.h"

#include <array>
#include <memory>
#include <stdexcept>
#include <thread>
#include <vector>

namespace drover {

namespace {

constexpr char kUnavailable[] = "Desktop control could not start. Reinstall DroverHand.";
constexpr char kClosed[] = "Desktop control stopped. Try again.";
constexpr char kFailed[] = "DroverHand had a problem. Close it and open it again to share this computer.";
constexpr DWORD kPipeSize = 64 * 1024;
constexpr DWORD kCloseWaitMs = 5000;
constexpr DWORD kExitWaitMs = 1000;
// desktop/main.c returns this when another program already controls this computer.
constexpr DWORD kBusy = 3;

struct Pipe {
    winrt::handle read;
    winrt::handle write;
};

Pipe MakePipe() {
    Pipe pipe;
    if (!CreatePipe(pipe.read.put(), pipe.write.put(), nullptr, kPipeSize)) throw std::runtime_error(kUnavailable);
    return pipe;
}

struct Attributes {
    // The program inherits its own two pipe ends and nothing else that this app has open.
    explicit Attributes(std::array<HANDLE, 2> handles) : handles_(handles) {
        SIZE_T size = 0;
        InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
        memory_.resize(size);
        const auto list = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(memory_.data());
        if (!InitializeProcThreadAttributeList(list, 1, 0, &size)) throw std::runtime_error(kUnavailable);
        list_ = list;
        for (const HANDLE handle : handles_) SetHandleInformation(handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);
        if (!UpdateProcThreadAttribute(list_, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles_.data(), sizeof(handles_), nullptr, nullptr)) {
            DeleteProcThreadAttributeList(list_);
            throw std::runtime_error(kUnavailable);
        }
    }
    ~Attributes() { DeleteProcThreadAttributeList(list_); }
    Attributes(const Attributes &) = delete;
    Attributes &operator=(const Attributes &) = delete;

    LPPROC_THREAD_ATTRIBUTE_LIST List() const { return list_; }

private:
    std::array<HANDLE, 2> handles_;
    std::vector<std::byte> memory_;
    LPPROC_THREAD_ATTRIBUTE_LIST list_ = nullptr;
};

winrt::handle MakeJob() {
    winrt::handle job(CreateJobObjectW(nullptr, nullptr));
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    // Only apps that a bot opened for the person ask to leave. A command cannot: its own job refuses.
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
    if (!job || !SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
        throw std::runtime_error(kUnavailable);
    }
    return job;
}

} // namespace

DesktopHelper &DesktopHelper::Shared() {
    // Never destroyed, because the reading thread can outlive the last window.
    static DesktopHelper &shared = *new DesktopHelper();
    return shared;
}

void DesktopHelper::Listen(const void *owner, std::function<void(std::string)> receive) {
    const std::lock_guard lock(listener_);
    owner_ = owner;
    receive_ = std::move(receive);
}

void DesktopHelper::Forget(const void *owner) {
    {
        const std::lock_guard lock(listener_);
        if (owner_ != owner) return;
        receive_ = nullptr;
    }
    End();
}

void DesktopHelper::End() {
    const std::lock_guard lock(gate_);
    if (!input_) return;
    winrt::handle process, job;
    const HANDLE self = GetCurrentProcess();
    DuplicateHandle(self, process_.get(), self, process.put(), SYNCHRONIZE, FALSE, 0);
    DuplicateHandle(self, job_.get(), self, job.put(), 0, FALSE, DUPLICATE_SAME_ACCESS);
    input_.close();
    std::thread([process = std::move(process), job = std::move(job)] {
        if (!process || WaitForSingleObject(process.get(), kCloseWaitMs) != WAIT_OBJECT_0) TerminateJobObject(job.get(), 1);
    }).detach();
}

void DesktopHelper::Fail() {
    {
        const std::lock_guard lock(gate_);
        failed_ = true;
    }
    End();
}

void DesktopHelper::Open() {
    const std::lock_guard lock(gate_);
    if (failed_) throw std::runtime_error(kFailed);
    if (process_) return;
    const auto program = ProgramFolder() / L"Desktop" / L"DroverHandDesktop.exe";
    std::wstring command = L"\"" + program.wstring() + L"\" " + Wide(DROVER_VERSION);
    Pipe input = MakePipe();
    Pipe output = MakePipe();
    winrt::handle job = MakeJob();
    const Attributes attributes({input.read.get(), output.write.get()});

    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = input.read.get();
    startup.StartupInfo.hStdOutput = output.write.get();
    startup.lpAttributeList = attributes.List();
    PROCESS_INFORMATION started{};
    // Suspended until it is in the job, so what it starts begins there too.
    const DWORD flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW;
    if (!CreateProcessW(program.c_str(), command.data(), nullptr, nullptr, TRUE, flags, nullptr, program.parent_path().c_str(), &startup.StartupInfo, &started)) {
        throw std::runtime_error(kUnavailable);
    }
    winrt::handle process(started.hProcess);
    const winrt::handle thread(started.hThread);
    if (!AssignProcessToJobObject(job.get(), process.get())) {
        TerminateProcess(process.get(), 1);
        throw std::runtime_error(kUnavailable);
    }
    ResumeThread(thread.get());
    process_ = std::move(process);
    input_ = std::move(input.write);
    job_ = std::move(job);
    std::thread([this, handle = output.read.detach()] { Read(handle); }).detach();
}

void DesktopHelper::Read(HANDLE output) {
    const winrt::handle owned(output);
    const auto tell = [this](std::string line) {
        const std::lock_guard lock(listener_);
        if (receive_) receive_(std::move(line));
    };
    std::string text;
    std::array<char, 4096> part;
    DWORD size = 0;
    while (ReadFile(output, part.data(), static_cast<DWORD>(part.size()), &size, nullptr) && size) {
        text.append(part.data(), size);
        for (size_t end = text.find('\n'); end != std::string::npos; end = text.find('\n')) {
            tell(text.substr(0, end));
            text.erase(0, end + 1);
        }
    }
    DWORD code = 0;
    {
        const std::lock_guard lock(gate_);
        input_.close();
        // The pipe closes a moment before the exit code is known.
        WaitForSingleObject(process_.get(), kExitWaitMs);
        GetExitCodeProcess(process_.get(), &code);
        process_.close();
        // Ends anything the program left running.
        job_.close();
    }
    tell(code == kBusy ? "busy" : "");
}

void DesktopHelper::Send(const std::string &line) {
    const std::lock_guard lock(gate_);
    const std::string text = line + '\n';
    DWORD written = 0;
    if (!input_ || !WriteFile(input_.get(), text.data(), static_cast<DWORD>(text.size()), &written, nullptr) || written != text.size()) {
        throw std::runtime_error(kClosed);
    }
}

void DesktopHelper::Close() {
    {
        const std::lock_guard lock(listener_);
        receive_ = nullptr;
    }
    winrt::handle process;
    {
        const std::lock_guard lock(gate_);
        if (!process_) return;
        DuplicateHandle(GetCurrentProcess(), process_.get(), GetCurrentProcess(), process.put(), SYNCHRONIZE, FALSE, 0);
        input_.close();
    }
    if (process) WaitForSingleObject(process.get(), kCloseWaitMs);
    const std::lock_guard lock(gate_);
    job_.close();
}

} // namespace drover
