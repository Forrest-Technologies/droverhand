#pragma once

#include "Reply.h"

#include <optional>
#include <string>

namespace drover {

struct SecretStatus {
    bool available = false;
    bool sessionOnly = false;
};

/// Sign-ins and other private values, in the person's keyring (the Secret Service of GNOME, KDE and
/// others). Without one they stay in memory and are gone when the app quits, as on an unsigned Mac
/// build. A locked keyring is a failure and never looks empty.
///
/// The calls run in order on a thread of their own, because the keyring can wait for the person.
/// They reply there.
class Secrets {
public:
    static Secrets &shared();
    void status(Reply<SecretStatus> reply);
    void get(const std::string &key, Reply<std::optional<std::string>> reply);
    void set(const std::string &key, const std::string &value, Reply<> reply);
    void remove(const std::string &key, Reply<> reply);
    void clearPrefix(const std::string &prefix, Reply<> reply);
};

} // namespace drover
