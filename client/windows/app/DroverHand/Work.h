#pragma once

#include "NativeModules.h"
#include "Network.h"

#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <system_error>
#include <thread>

#include <objbase.h>

namespace drover {

namespace rn = winrt::Microsoft::ReactNative;

/** Runs a task on a Windows worker thread. Tasks may wait on the network or a device. */
inline bool Work(std::function<void()> task) {
    auto held = std::make_unique<std::function<void()>>(std::move(task));
    TP_CALLBACK_ENVIRON environment;
    InitializeThreadpoolEnvironment(&environment);
    SetThreadpoolCallbackRunsLong(&environment);
    const auto run = [](PTP_CALLBACK_INSTANCE, void *context) {
        const std::unique_ptr<std::function<void()>> owned(static_cast<std::function<void()> *>(context));
        const HRESULT com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        (*owned)();
        if (SUCCEEDED(com)) CoUninitialize();
    };
    if (!TrySubmitThreadpoolCallback(run, held.get(), &environment)) return false;
    held.release();
    return true;
}

/** Runs tasks one at a time, in the order they were added. */
class Line : public std::enable_shared_from_this<Line> {
public:
    void Add(std::function<void()> task) {
        const std::lock_guard lock(gate_);
        tasks_.push_back(std::move(task));
        if (!running_) running_ = Work([line = shared_from_this()] { line->Run(); });
    }

private:
    void Run() {
        while (true) {
            std::function<void()> task;
            {
                const std::lock_guard lock(gate_);
                running_ = !tasks_.empty();
                if (!running_) return;
                task = std::move(tasks_.front());
                tasks_.pop_front();
            }
            task();
        }
    }

    std::mutex gate_;
    std::deque<std::function<void()>> tasks_;
    bool running_ = false;
};

/** Runs a task that shows a system dialog. The window keeps drawing while the dialog is open. */
inline void Dialog(std::function<void()> task) {
    std::thread([task = std::move(task)] {
        const HRESULT com = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE);
        task();
        if (SUCCEEDED(com)) CoUninitialize();
    }).detach();
}

/** Settles a promise with a task's result. Windows error text can hold a path, so it is never shown. */
template <class T, class Task>
void Settle(const rn::ReactPromise<T> &promise, const char *code, const char *fallback, const Task &task) noexcept {
    const auto reject = [&](const char *kind, const char *message) { promise.Reject(rn::ReactError{kind, message}); };
    try {
        if constexpr (std::is_void_v<T>) {
            task();
            promise.Resolve();
        } else {
            promise.Resolve(task());
        }
    } catch (const NetworkError &error) {
        reject(error.code, error.what());
    } catch (const std::system_error &) {
        reject(code, fallback);
    } catch (const std::runtime_error &error) {
        reject(code, error.what());
    } catch (...) {
        reject(code, fallback);
    }
}

template <class T, class Task>
void Answer(rn::ReactPromise<T> promise, const char *code, const char *fallback, Task task) {
    if (!Work([promise, code, fallback, task = std::move(task)] { Settle(promise, code, fallback, task); })) {
        promise.Reject(rn::ReactError{code, fallback});
    }
}

} // namespace drover
