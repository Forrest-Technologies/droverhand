#include "Window.h"
#include "Fields.h"
#include "Reply.h"

#include "GtkAppWindow.h"
#include "PlatformServices.h"
#include "RnView.h"

#include <algorithm>
#include <map>
#include <set>

#include <gtk/gtk.h>

namespace drover {

namespace {

constexpr int kSmallest = -2;
constexpr int kLargest = 5;
constexpr double kLookAgainMs = 100;
constexpr char kAppId[] = "com.forresttechnologies.drover.client";
// Not the path that belongs to the name. GTK offers the same interface there for Basalt, which would
// answer in place of this window. launch.c has the same path.
constexpr char kAppPath[] = "/com/forresttechnologies/drover/handover";
constexpr char kLinkStart[] = "com.forresttechnologies.drover.client://";
constexpr char kNotifications[] = "org.freedesktop.Notifications";
constexpr char kNotificationsPath[] = "/org/freedesktop/Notifications";
constexpr char kPortal[] = "org.freedesktop.portal.Desktop";
constexpr char kPortalPath[] = "/org/freedesktop/portal/desktop";
constexpr char kSettings[] = "org.freedesktop.portal.Settings";
constexpr char kAppearance[] = "org.freedesktop.appearance";
constexpr char kColorScheme[] = "color-scheme";
constexpr char kComposing[] = "drover-composing";

/// How a desktop starts an app that already runs.
/// https://specifications.freedesktop.org/desktop-entry-spec/latest/dbus.html
constexpr char kApplication[] =
    "<node><interface name='org.freedesktop.Application'>"
    "<method name='Activate'><arg type='a{sv}' direction='in'/></method>"
    "<method name='Open'><arg type='as' direction='in'/><arg type='a{sv}' direction='in'/></method>"
    "<method name='ActivateAction'><arg type='s' direction='in'/><arg type='av' direction='in'/><arg type='a{sv}' direction='in'/></method>"
    "</interface></node>";

struct FreeVariant {
    void operator()(GVariant *value) const { g_variant_unref(value); }
};
using Variant = std::unique_ptr<GVariant, FreeVariant>;

struct FreeKeyFile {
    void operator()(GKeyFile *file) const { g_key_file_unref(file); }
};

std::string settingsFile() {
    const Text path(g_build_filename(g_get_user_config_dir(), "droverhand", "window.ini", nullptr));
    return path.get();
}

int readZoom() {
    const std::unique_ptr<GKeyFile, FreeKeyFile> file(g_key_file_new());
    if (!g_key_file_load_from_file(file.get(), settingsFile().c_str(), G_KEY_FILE_NONE, nullptr)) return 0;
    return std::clamp(g_key_file_get_integer(file.get(), "Window", "Zoom", nullptr), kSmallest, kLargest);
}

void writeZoom(int step) {
    const std::unique_ptr<GKeyFile, FreeKeyFile> file(g_key_file_new());
    const std::string path = settingsFile();
    g_key_file_load_from_file(file.get(), path.c_str(), G_KEY_FILE_KEEP_COMMENTS, nullptr);
    g_key_file_set_integer(file.get(), "Window", "Zoom", step);
    const Text folder(g_path_get_dirname(path.c_str()));
    g_mkdir_with_parents(folder.get(), 0700);
    g_key_file_save_to_file(file.get(), path.c_str(), nullptr);
}

/// Brings the window to the front. The token proves to the desktop that the person asked for it.
void present(const std::string &token) {
    GtkWindow *window = basalt::gtkAppWindow();
    if (!window) return;
    if (!token.empty()) gtk_window_set_startup_id(window, token.c_str());
    gtk_window_present(window);
}

/// The React Native field around the widget that has focus.
int fieldOf(GtkWidget *widget) {
    for (; widget; widget = gtk_widget_get_parent(widget)) {
        if (RN_IS_VIEW(widget)) return rn_view_get_tag(RN_VIEW(widget));
    }
    return 0;
}

/// Whether an input method is composing text in this widget. Its keys belong to the input method.
bool composing(GtkWidget *widget) {
    if (!GTK_IS_TEXT(widget) && !GTK_IS_TEXT_VIEW(widget)) return false;
    if (!g_object_get_data(G_OBJECT(widget), kComposing)) {
        // 1 stands for no text, because 0 is the same as no data. Composing starts with a key, and
        // each key comes through here first.
        g_object_set_data(G_OBJECT(widget), kComposing, GINT_TO_POINTER(1));
        g_signal_connect(widget, "preedit-changed", G_CALLBACK(+[](GtkWidget *source, const char *text, gpointer) {
            g_object_set_data(G_OBJECT(source), kComposing, GINT_TO_POINTER(text && *text ? 2 : 1));
        }), nullptr);
    }
    return GPOINTER_TO_INT(g_object_get_data(G_OBJECT(widget), kComposing)) == 2;
}

void setDark(bool dark) {
    GtkSettings *settings = gtk_settings_get_default();
    if (settings) g_object_set(settings, "gtk-application-prefer-dark-theme", dark, nullptr);
}

/// The desktop's answer can hold a value in a value, depending on the age of the portal.
void useColorScheme(GVariant *given) {
    Variant value(g_variant_ref(given));
    while (g_variant_is_of_type(value.get(), G_VARIANT_TYPE_VARIANT)) value.reset(g_variant_get_variant(value.get()));
    if (g_variant_is_of_type(value.get(), G_VARIANT_TYPE_UINT32)) setDark(g_variant_get_uint32(value.get()) == 1);
}

} // namespace

struct Window::Parts {
    Events events;
    HeldKeys held;
    std::set<guint> down;
    GDBusConnection *bus = nullptr;
    /// Whether the desktop reads marks such as &amp; in the text of a notification. Unknown at first.
    enum class Markup { Unknown, Yes, No } markup = Markup::Unknown;
    std::set<guint32> shown;
    std::map<guint32, std::string> tokens;

    void watchWindow() {
        GtkWindow *window = basalt::gtkAppWindow();
        if (!window) return basalt::postDelayed(kLookAgainMs, [this] { watchWindow(); });
        GtkEventController *keys = gtk_event_controller_key_new();
        // Before the field, which would act on the key.
        gtk_event_controller_set_propagation_phase(keys, GTK_PHASE_CAPTURE);
        g_signal_connect(keys, "key-pressed", G_CALLBACK(+[](GtkEventControllerKey *, guint key, guint code, GdkModifierType state, gpointer self) -> gboolean {
            return static_cast<Parts *>(self)->pressed(key, code, state);
        }), this);
        g_signal_connect(keys, "key-released", G_CALLBACK(+[](GtkEventControllerKey *, guint, guint code, GdkModifierType, gpointer self) {
            static_cast<Parts *>(self)->down.erase(code);
        }), this);
        g_signal_connect(window, "notify::is-active", G_CALLBACK(+[](GtkWindow *, GParamSpec *, gpointer self) {
            // A key that is released in another window never says so here.
            static_cast<Parts *>(self)->down.clear();
        }), this);
        gtk_widget_add_controller(GTK_WIDGET(window), keys);
        focusFields(window);
    }

    bool pressed(guint key, guint code, GdkModifierType state) {
        const bool repeat = !down.insert(code).second;
        if (const Zoom zoom = zoomOf(key, state); zoom != Zoom::None) {
            Window &window = shared();
            const int step = zoom == Zoom::Reset ? 0 : std::clamp(window.zoom_ + (zoom == Zoom::In ? 1 : -1), kSmallest, kLargest);
            if (step != window.zoom_) {
                window.zoom_ = step;
                writeZoom(step);
                events.zoom(step);
            }
            return true;
        }
        GtkWindow *window = basalt::gtkAppWindow();
        GtkWidget *focus = window ? gtk_window_get_focus(window) : nullptr;
        if (!focus || composing(focus)) return false;
        KeyPress press{fieldOf(focus), keyName(key)};
        press.ctrl = state & GDK_CONTROL_MASK;
        press.shift = state & GDK_SHIFT_MASK;
        press.alt = state & GDK_ALT_MASK;
        press.super = state & (GDK_SUPER_MASK | GDK_META_MASK);
        press.repeat = repeat;
        if (!held.takes(press)) return false;
        events.key(press);
        return true;
    }

    void connect() {
        g_bus_get(G_BUS_TYPE_SESSION, nullptr, [](GObject *, GAsyncResult *result, gpointer self) {
            // Without a session bus, the app only lacks the three things below.
            GDBusConnection *bus = g_bus_get_finish(result, nullptr);
            if (!bus) return;
            auto *parts = static_cast<Parts *>(self);
            parts->bus = bus;
            parts->offerApplication();
            parts->followTheme();
            parts->watchNotifications();
        }, this);
    }

    /// A second start of the app, and a link, reach this window instead of opening another one.
    void offerApplication() {
        static const GDBusInterfaceVTable calls = {
            [](GDBusConnection *, const char *, const char *, const char *, const char *method, GVariant *given, GDBusMethodInvocation *call, gpointer self) {
                static_cast<Parts *>(self)->called(method, given);
                g_dbus_method_invocation_return_value(call, nullptr);
            },
            nullptr, nullptr, {},
        };
        GDBusNodeInfo *node = g_dbus_node_info_new_for_xml(kApplication, nullptr);
        const guint offered = g_dbus_connection_register_object(bus, kAppPath, node->interfaces[0], &calls, this, nullptr, nullptr);
        g_dbus_node_info_unref(node);
        // Whoever has the name must answer. Without it, a second start opens a window of its own.
        if (offered) g_bus_own_name_on_connection(bus, kAppId, G_BUS_NAME_OWNER_FLAGS_DO_NOT_QUEUE, nullptr, nullptr, nullptr, nullptr);
    }

    void called(const std::string &method, GVariant *given) {
        const Variant about(g_variant_get_child_value(given, g_variant_n_children(given) - 1));
        const char *token = nullptr;
        if (!g_variant_lookup(about.get(), "activation-token", "&s", &token)) g_variant_lookup(about.get(), "desktop-startup-id", "&s", &token);
        present(token ? token : "");
        if (method != "Open") return;
        const Variant links(g_variant_get_child_value(given, 0));
        GVariantIter each;
        const char *link = nullptr;
        g_variant_iter_init(&each, links.get());
        while (g_variant_iter_next(&each, "&s", &link)) {
            if (g_str_has_prefix(link, kLinkStart)) events.link(link);
        }
    }

    /// GTK itself does not follow the dark style of GNOME and KDE. Basalt reports what GTK uses.
    void followTheme() {
        g_dbus_connection_signal_subscribe(bus, kPortal, kSettings, "SettingChanged", kPortalPath, kAppearance, G_DBUS_SIGNAL_FLAGS_NONE,
            [](GDBusConnection *, const char *, const char *, const char *, const char *, GVariant *given, gpointer) {
                const char *key = nullptr;
                GVariant *value = nullptr;
                g_variant_get(given, "(&s&sv)", nullptr, &key, &value);
                const Variant owned(value);
                if (g_strcmp0(key, kColorScheme) == 0) useColorScheme(value);
            }, nullptr, nullptr);
        g_dbus_connection_call(bus, kPortal, kPortalPath, kSettings, "Read", g_variant_new("(ss)", kAppearance, kColorScheme), G_VARIANT_TYPE("(v)"),
            G_DBUS_CALL_FLAGS_NONE, -1, nullptr,
            [](GObject *source, GAsyncResult *result, gpointer) {
                const Variant answer(g_dbus_connection_call_finish(G_DBUS_CONNECTION(source), result, nullptr));
                if (!answer) return;
                const Variant value(g_variant_get_child_value(answer.get(), 0));
                useColorScheme(value.get());
            }, nullptr);
    }

    void watchNotifications() {
        g_dbus_connection_signal_subscribe(bus, kNotifications, kNotifications, nullptr, kNotificationsPath, nullptr, G_DBUS_SIGNAL_FLAGS_NONE,
            [](GDBusConnection *, const char *, const char *, const char *, const char *name, GVariant *given, gpointer data) {
                auto *self = static_cast<Parts *>(data);
                if (g_variant_n_children(given) != 2) return;
                const Variant first(g_variant_get_child_value(given, 0));
                const Variant second(g_variant_get_child_value(given, 1));
                if (!g_variant_is_of_type(first.get(), G_VARIANT_TYPE_UINT32)) return;
                const guint32 id = g_variant_get_uint32(first.get());
                // The signals are about the notifications of all programs.
                if (!self->shown.contains(id)) return;
                const std::string signal = name;
                if (signal == "ActivationToken" && g_variant_is_of_type(second.get(), G_VARIANT_TYPE_STRING)) {
                    self->tokens[id] = g_variant_get_string(second.get(), nullptr);
                } else if (signal == "ActionInvoked") {
                    present(self->tokens[id]);
                } else if (signal == "NotificationClosed") {
                    self->shown.erase(id);
                    self->tokens.erase(id);
                }
            }, this, nullptr);
        g_dbus_connection_call(bus, kNotifications, kNotificationsPath, kNotifications, "GetCapabilities", nullptr, G_VARIANT_TYPE("(as)"),
            G_DBUS_CALL_FLAGS_NONE, -1, nullptr,
            [](GObject *source, GAsyncResult *result, gpointer data) {
                const Variant answer(g_dbus_connection_call_finish(G_DBUS_CONNECTION(source), result, nullptr));
                auto *self = static_cast<Parts *>(data);
                self->markup = Markup::No;
                if (!answer) return;
                const Variant names(g_variant_get_child_value(answer.get(), 0));
                const std::unique_ptr<const char *, Free> list(g_variant_get_strv(names.get(), nullptr));
                if (g_strv_contains(list.get(), "body-markup")) self->markup = Markup::Yes;
            }, this);
    }

    void show(const std::string &title, const std::string &body, bool urgent) {
        if (!bus) return;
        const Text escaped(g_markup_escape_text(body.c_str(), -1));
        GVariantBuilder actions;
        g_variant_builder_init(&actions, G_VARIANT_TYPE("as"));
        // This is the click on the notification itself, which shows no button.
        g_variant_builder_add(&actions, "s", "default");
        g_variant_builder_add(&actions, "s", "Open");
        GVariantBuilder hints;
        g_variant_builder_init(&hints, G_VARIANT_TYPE("a{sv}"));
        g_variant_builder_add(&hints, "{sv}", "desktop-entry", g_variant_new_string(kAppId));
        g_variant_builder_add(&hints, "{sv}", "urgency", g_variant_new_byte(urgent ? 2 : 1));
        // An unknown desktop gets the escaped text, which can look odd but cannot be misread.
        GVariant *given = g_variant_new("(susssasa{sv}i)", "DroverHand", 0U, kAppId, title.c_str(),
            markup == Markup::No ? body.c_str() : escaped.get(), &actions, &hints, -1);
        g_dbus_connection_call(bus, kNotifications, kNotificationsPath, kNotifications, "Notify", given, G_VARIANT_TYPE("(u)"),
            G_DBUS_CALL_FLAGS_NONE, -1, nullptr,
            [](GObject *source, GAsyncResult *result, gpointer data) {
                const Variant answer(g_dbus_connection_call_finish(G_DBUS_CONNECTION(source), result, nullptr));
                if (!answer) return;
                guint32 id = 0;
                g_variant_get(answer.get(), "(u)", &id);
                static_cast<Parts *>(data)->shown.insert(id);
            }, this);
    }
};

Window::Window() : zoom_(readZoom()) {}

Window &Window::shared() {
    // Never destroyed, because the callbacks of GTK and D-Bus hold it.
    static Window &window = *new Window();
    return window;
}

void Window::start(Events events) {
    if (parts_) return;
    showFields();
    parts_ = std::make_unique<Parts>();
    parts_->events = std::move(events);
    parts_->watchWindow();
    parts_->connect();
}

void Window::holdKeys(int field, const std::vector<std::string> &keys) {
    if (parts_) parts_->held.hold(field, keys);
}

void Window::notify(const std::string &title, const std::string &body, bool urgent) {
    GtkWindow *window = basalt::gtkAppWindow();
    if (parts_ && !(window && gtk_window_is_active(window))) parts_->show(title, body, urgent);
}

} // namespace drover
