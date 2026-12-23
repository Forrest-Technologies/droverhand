#include "Keys.h"

namespace drover {

std::string keyName(guint key) {
    switch (key) {
    case GDK_KEY_Return:
    case GDK_KEY_KP_Enter:
    case GDK_KEY_ISO_Enter:
        return "Enter";
    case GDK_KEY_Tab:
    case GDK_KEY_KP_Tab:
    case GDK_KEY_ISO_Left_Tab:
        return "Tab";
    case GDK_KEY_Escape:
        return "Escape";
    case GDK_KEY_Up:
    case GDK_KEY_KP_Up:
        return "ArrowUp";
    case GDK_KEY_Down:
    case GDK_KEY_KP_Down:
        return "ArrowDown";
    default:
        return {};
    }
}

Zoom zoomOf(guint key, GdkModifierType state) {
    if (!(state & GDK_CONTROL_MASK) || state & (GDK_ALT_MASK | GDK_SUPER_MASK | GDK_META_MASK)) return Zoom::None;
    switch (key) {
    // Some keyboards need Shift for the plus, and some have it on the key of the equals sign.
    case GDK_KEY_plus:
    case GDK_KEY_equal:
    case GDK_KEY_KP_Add:
        return Zoom::In;
    case GDK_KEY_minus:
    case GDK_KEY_KP_Subtract:
        return Zoom::Out;
    case GDK_KEY_0:
    case GDK_KEY_KP_0:
        return Zoom::Reset;
    default:
        return Zoom::None;
    }
}

void HeldKeys::hold(int field, const std::vector<std::string> &keys) {
    if (keys.empty()) held_.erase(field);
    else held_[field] = std::set<std::string>(keys.begin(), keys.end());
}

bool HeldKeys::takes(const KeyPress &press) const {
    const auto found = held_.find(press.field);
    if (found == held_.end() || press.key.empty()) return false;
    // The same order as in client/src/TextField.linux.tsx.
    std::string name;
    if (press.ctrl) name += "Ctrl+";
    if (press.alt) name += "Alt+";
    if (press.shift) name += "Shift+";
    if (press.super) name += "Super+";
    return found->second.contains(name + press.key);
}

} // namespace drover
