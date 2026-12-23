#pragma once

#include <functional>
#include <memory>
#include <string>

#include <glib-object.h>

namespace drover {

/// Where a result goes. Exactly one of the two is called, once.
template <class... Result> struct Reply {
    std::function<void(Result...)> done;
    std::function<void(const std::string &problem)> failed;
};

struct Unref {
    void operator()(void *object) const { g_object_unref(object); }
};
/// Holds one reference to a GObject.
template <class Type> using Object = std::unique_ptr<Type, Unref>;

struct FreeError {
    void operator()(GError *error) const { g_error_free(error); }
};
using Error = std::unique_ptr<GError, FreeError>;

struct Free {
    void operator()(void *memory) const { g_free(memory); }
};
using Text = std::unique_ptr<char, Free>;

} // namespace drover
