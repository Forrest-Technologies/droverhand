#include "Secrets.h"

#include <condition_variable>
#include <deque>
#include <map>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

#include <gio/gio.h>
#include <libsecret/secret.h>

namespace drover {

namespace {

constexpr char kFailed[] = "Secure storage is unavailable.";
constexpr char kApplication[] = "DroverHand";
constexpr char kProbe[] = "drover.native.probe";

const SecretSchema kSchema = {
    "com.forresttechnologies.drover.client",
    SECRET_SCHEMA_NONE,
    {{"application", SECRET_SCHEMA_ATTRIBUTE_STRING}, {"key", SECRET_SCHEMA_ATTRIBUTE_STRING}},
    0, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
};

/// Asks the person to unlock what is locked.
constexpr auto kUnlocking = static_cast<SecretSearchFlags>(SECRET_SEARCH_ALL | SECRET_SEARCH_UNLOCK);

struct FreeSecret {
    void operator()(char *text) const { secret_password_free(text); }
};

/// This desktop has no keyring at all, which is not the same as one that is locked or refuses.
struct NoKeyring {};

void check(GError *raised) {
    const Error error(raised);
    if (!error) return;
    if (error->domain == G_DBUS_ERROR) {
        switch (error->code) {
        case G_DBUS_ERROR_SERVICE_UNKNOWN:
        case G_DBUS_ERROR_NAME_HAS_NO_OWNER:
        case G_DBUS_ERROR_SPAWN_SERVICE_NOT_FOUND:
        case G_DBUS_ERROR_SPAWN_FILE_INVALID:
        case G_DBUS_ERROR_SPAWN_EXEC_FAILED:
        case G_DBUS_ERROR_SPAWN_CHILD_EXITED:
            throw NoKeyring();
        default:
            break;
        }
    }
    throw std::runtime_error(kFailed);
}

/// Everything here runs on the thread of Line.
class Keyring {
public:
    SecretStatus status() {
        if (sessionOnly_) return {false, true};
        try {
            // Reading alone does not prove that a value can be kept.
            store(kProbe, "probe");
            erase(kProbe);
            return {true, false};
        } catch (const NoKeyring &) {
            sessionOnly_ = true;
            return {false, true};
        } catch (const std::runtime_error &) {
            return {false, false};
        }
    }

    std::optional<std::string> get(const std::string &key) {
        return either<std::optional<std::string>>(
            [&]() -> std::optional<std::string> {
                GError *error = nullptr;
                const std::unique_ptr<char, FreeSecret> value(
                    secret_password_lookup_sync(&kSchema, nullptr, &error, "application", kApplication, "key", key.c_str(), nullptr));
                check(error);
                if (value) return std::string(value.get());
                // libsecret also says nothing when the person refuses to unlock the keyring.
                if (!keysOf(key.c_str(), SECRET_SEARCH_ALL).empty()) throw std::runtime_error(kFailed);
                return std::nullopt;
            },
            [&]() -> std::optional<std::string> {
                const auto found = memory_.find(key);
                if (found == memory_.end()) return std::nullopt;
                return found->second;
            });
    }

    void set(const std::string &key, const std::string &value) {
        either<void>([&] { store(key, value); }, [&] { memory_[key] = value; });
    }

    void remove(const std::string &key) {
        either<void>([&] { erase(key); }, [&] { memory_.erase(key); });
    }

    void clearPrefix(const std::string &prefix) {
        either<void>(
            [&] {
                for (const auto &key : keysOf(nullptr, kUnlocking)) {
                    if (key.starts_with(prefix)) clear(key);
                }
            },
            [&] { std::erase_if(memory_, [&](const auto &item) { return item.first.starts_with(prefix); }); });
    }

private:
    template <class Result, class Kept, class Remembered> Result either(Kept kept, Remembered remembered) {
        if (!sessionOnly_) {
            try {
                return kept();
            } catch (const NoKeyring &) {
                sessionOnly_ = true;
            }
        }
        return remembered();
    }

    static void store(const std::string &key, const std::string &value) {
        GError *error = nullptr;
        const std::string label = "DroverHand: " + key;
        secret_password_store_sync(&kSchema, SECRET_COLLECTION_DEFAULT, label.c_str(), value.c_str(), nullptr, &error,
            "application", kApplication, "key", key.c_str(), nullptr);
        check(error);
    }

    static void clear(const std::string &key) {
        GError *error = nullptr;
        secret_password_clear_sync(&kSchema, nullptr, &error, "application", kApplication, "key", key.c_str(), nullptr);
        check(error);
    }

    static void erase(const std::string &key) {
        if (!keysOf(key.c_str(), kUnlocking).empty()) clear(key);
    }

    /// The keys that the keyring holds, all of them or one. Fails when one is locked, because
    /// reading and clearing skip a locked item without a word.
    static std::vector<std::string> keysOf(const char *only, SecretSearchFlags flags) {
        GError *error = nullptr;
        GList *items = only
            ? secret_password_search_sync(&kSchema, flags, nullptr, &error, "application", kApplication, "key", only, nullptr)
            : secret_password_search_sync(&kSchema, flags, nullptr, &error, "application", kApplication, nullptr);
        std::vector<std::string> keys;
        bool locked = false;
        for (const GList *item = items; item; item = item->next) {
            if (SECRET_IS_ITEM(item->data) && secret_item_get_locked(SECRET_ITEM(item->data))) locked = true;
            GHashTable *attributes = secret_retrievable_get_attributes(SECRET_RETRIEVABLE(item->data));
            const auto *key = static_cast<const char *>(g_hash_table_lookup(attributes, "key"));
            if (key) keys.emplace_back(key);
            g_hash_table_unref(attributes);
        }
        g_list_free_full(items, g_object_unref);
        check(error);
        if (locked) throw std::runtime_error(kFailed);
        return keys;
    }

    bool sessionOnly_ = false;
    std::map<std::string, std::string> memory_;
};

/// Runs work in order on one thread. Never destroyed, because the keyring can still wait for the
/// person when the app quits.
class Line {
public:
    static Line &shared() {
        static Line &line = *new Line();
        return line;
    }

    void add(std::function<void(Keyring &)> work) {
        {
            const std::lock_guard lock(gate_);
            waiting_.push_back(std::move(work));
        }
        changed_.notify_one();
    }

private:
    Line() {
        std::thread([this] {
            Keyring keyring;
            while (true) {
                std::unique_lock lock(gate_);
                changed_.wait(lock, [this] { return !waiting_.empty(); });
                const auto work = std::move(waiting_.front());
                waiting_.pop_front();
                lock.unlock();
                work(keyring);
            }
        }).detach();
    }

    std::mutex gate_;
    std::condition_variable changed_;
    std::deque<std::function<void(Keyring &)>> waiting_;
};

template <class Work, class... Result> void run(Reply<Result...> reply, Work work) {
    Line::shared().add([reply = std::move(reply), work = std::move(work)](Keyring &keyring) {
        try {
            if constexpr (sizeof...(Result) == 0) {
                work(keyring);
                reply.done();
            } else {
                reply.done(work(keyring));
            }
        } catch (const std::runtime_error &problem) {
            reply.failed(problem.what());
        }
    });
}

} // namespace

Secrets &Secrets::shared() {
    static Secrets secrets;
    return secrets;
}

void Secrets::status(Reply<SecretStatus> reply) {
    run(std::move(reply), [](Keyring &keyring) { return keyring.status(); });
}

void Secrets::get(const std::string &key, Reply<std::optional<std::string>> reply) {
    run(std::move(reply), [key](Keyring &keyring) { return keyring.get(key); });
}

void Secrets::set(const std::string &key, const std::string &value, Reply<> reply) {
    run(std::move(reply), [key, value](Keyring &keyring) { keyring.set(key, value); });
}

void Secrets::remove(const std::string &key, Reply<> reply) {
    run(std::move(reply), [key](Keyring &keyring) { keyring.remove(key); });
}

void Secrets::clearPrefix(const std::string &prefix, Reply<> reply) {
    run(std::move(reply), [prefix](Keyring &keyring) { keyring.clearPrefix(prefix); });
}

} // namespace drover
