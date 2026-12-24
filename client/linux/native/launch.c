// The program "droverhand" that a person starts. Hands a link or a second start to the window that is
// already open, and starts the app when there is none. The app itself takes no part in this, because
// Basalt starts a new window each time.
#include <gio/gio.h>
#include <unistd.h>

static const char NAME[] = "com.forresttechnologies.drover.client";
// Window.cpp says why this is not the path that belongs to the name.
static const char PATH[] = "/com/forresttechnologies/drover/handover";

/// True when the open window took it.
static gboolean hand_over(const char *link) {
    GDBusConnection *bus = g_bus_get_sync(G_BUS_TYPE_SESSION, NULL, NULL);
    if (!bus) return FALSE;
    GVariantBuilder about;
    g_variant_builder_init(&about, G_VARIANT_TYPE_VARDICT);
    // Proves to the desktop that the person asked for the window.
    const char *names[][2] = {{"XDG_ACTIVATION_TOKEN", "activation-token"}, {"DESKTOP_STARTUP_ID", "desktop-startup-id"}};
    for (gsize index = 0; index < G_N_ELEMENTS(names); index++) {
        const char *token = g_getenv(names[index][0]);
        if (token) g_variant_builder_add(&about, "{sv}", names[index][1], g_variant_new_string(token));
    }
    const char *links[] = {link, NULL};
    GVariant *given = link ? g_variant_new("(^asa{sv})", links, &about) : g_variant_new("(a{sv})", &about);
    GVariant *answer = g_dbus_connection_call_sync(bus, NAME, PATH, "org.freedesktop.Application", link ? "Open" : "Activate",
        given, NULL, G_DBUS_CALL_FLAGS_NO_AUTO_START, 5000, NULL, NULL);
    const gboolean taken = answer != NULL;
    if (answer) g_variant_unref(answer);
    g_object_unref(bus);
    return taken;
}

int main(int count, char **given) {
    const char *link = count > 1 ? given[1] : NULL;
    if (hand_over(link)) return 0;
    // The app lies beside this file, also when /usr/bin only holds a link to it.
    char *self = g_file_read_link("/proc/self/exe", NULL);
    if (self) {
        char *folder = g_path_get_dirname(self);
        char *program = g_build_filename(folder, "DroverHand", NULL);
        char *bundle = g_build_filename(folder, "drover.jsbundle", NULL);
        char *arguments[] = {program, bundle, "Drover", (char *)link, NULL};
        execv(program, arguments);
    }
    g_printerr("DroverHand could not start. Install it again.\n");
    return 1;
}
