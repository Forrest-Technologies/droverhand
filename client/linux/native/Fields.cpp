#include "Fields.h"

#include <algorithm>
#include <string>

#include <gtk/gtk.h>

namespace drover {

namespace {

GBytes *(*contentsOf)(GtkAccessibleText *, unsigned, unsigned) = nullptr;

/// GTK before 4.18 gives the real text of a hidden field, such as a password.
GBytes *contents(GtkAccessibleText *self, unsigned start, unsigned end) {
    GtkText *field = GTK_TEXT(self);
    if (gtk_text_get_visibility(field)) return contentsOf(self, start, end);
    end = std::min(end, gtk_entry_buffer_get_length(gtk_text_get_buffer(field)));
    std::string dots;
    for (; start < end; start++) dots += "•";
    // The zero at the end belongs to it, as in GTK.
    return g_bytes_new(dots.c_str(), dots.size() + 1);
}

/// GTK before 4.18 announces a change twice: with the real text, and with contents(). This leaves the
/// second. It runs before the handlers of the signal.
gboolean announceOnce(GSignalInvocationHint *, guint, const GValue *given, gpointer) {
    GObject *field = G_OBJECT(g_value_get_object(given));
    gpointer announcer = GTK_IS_TEXT(field) ? g_object_get_data(field, "accessible-text-data") : nullptr;
    if (announcer) g_signal_handlers_disconnect_by_data(field, announcer);
    return TRUE;
}

} // namespace

void showFields() {
    gpointer kind = g_type_class_ref(GTK_TYPE_TEXT);
    // GTK leaves this widget out, because in its own apps the entry around it speaks for it. Basalt
    // uses it without an entry.
    gtk_widget_class_set_accessible_role(GTK_WIDGET_CLASS(kind), GTK_ACCESSIBLE_ROLE_TEXT_BOX);
    auto *text = static_cast<GtkAccessibleTextInterface *>(g_type_interface_peek(kind, GTK_TYPE_ACCESSIBLE_TEXT));
    contentsOf = text->get_contents;
    text->get_contents = contents;
    for (const char *signal : {"insert-text", "delete-text"}) {
        g_signal_add_emission_hook(g_signal_lookup(signal, GTK_TYPE_EDITABLE), 0, announceOnce, nullptr, nullptr);
    }
}

} // namespace drover
