#pragma once

#include <map>
#include <set>
#include <string>
#include <vector>

#include <gdk/gdk.h>

namespace drover {

struct KeyPress {
    /// React Native's number of the field that has focus.
    int field = 0;
    std::string key;
    bool ctrl = false;
    bool shift = false;
    bool alt = false;
    bool super = false;
    bool repeat = false;
};

/// The name that React Native gives a key, or nothing for one that no field can claim.
std::string keyName(guint key);

/// What a key does to the size of the app's content: 1, -1, 0 for the normal size, or nothing.
enum class Zoom { None, In, Out, Reset };
Zoom zoomOf(guint key, GdkModifierType state);

/// The keys that a field gave to the app, such as Enter to send. Written as "Ctrl+Enter".
class HeldKeys {
public:
    /// An empty list gives all keys back to the field.
    void hold(int field, const std::vector<std::string> &keys);
    /// Whether the app gets this key and not the field.
    bool takes(const KeyPress &press) const;

private:
    std::map<int, std::set<std::string>> held_;
};

} // namespace drover
