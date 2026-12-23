#include "Fields.h"

#include "GtkTextPeer.h"
#include "RnView.h"

#include <algorithm>
#include <string>

namespace drover {

namespace {

constexpr char kShown[] = "drover-shown";

void (*rootOf)(GtkWidget *) = nullptr;
GBytes *(*contentsOf)(GtkAccessibleText *, unsigned, unsigned) = nullptr;
GBytes *(*contentsAtOf)(GtkAccessibleText *, unsigned, GtkAccessibleTextGranularity, unsigned *, unsigned *) = nullptr;

/// GTK leaves this widget out, because in its own apps the entry around it speaks for it. Basalt uses
/// it without an entry. A role can only change before the field is on the screen, as it is here.
void root(GtkWidget *field) {
    if (RN_IS_VIEW(gtk_widget_get_parent(field)) && !g_object_get_data(G_OBJECT(field), kShown)) {
        g_object_set_data(G_OBJECT(field), kShown, GINT_TO_POINTER(1));
        g_object_set(field, "accessible-role", GTK_ACCESSIBLE_ROLE_TEXT_BOX, nullptr);
    }
    rootOf(field);
}

unsigned lengthOf(GtkText *field) {
    return gtk_entry_buffer_get_length(gtk_text_get_buffer(field));
}

/// GTK before 4.18 gives the real text of a hidden field, such as a password.
GBytes *contents(GtkAccessibleText *self, unsigned start, unsigned end) {
    GtkText *field = GTK_TEXT(self);
    if (gtk_text_get_visibility(field)) return contentsOf(self, start, end);
    end = std::min(end, lengthOf(field));
    std::string dots;
    for (; start < end; start++) dots += "•";
    // The zero at the end belongs to it, as in GTK.
    return g_bytes_new(dots.c_str(), dots.size() + 1);
}

/// GTK reads this from what the field draws. That can be the letter that was typed last.
GBytes *contentsAt(GtkAccessibleText *self, unsigned offset, GtkAccessibleTextGranularity size, unsigned *start, unsigned *end) {
    GtkText *field = GTK_TEXT(self);
    if (gtk_text_get_visibility(field)) return contentsAtOf(self, offset, size, start, end);
    const unsigned length = lengthOf(field);
    const bool one = size == GTK_ACCESSIBLE_TEXT_GRANULARITY_CHARACTER;
    *start = one ? std::min(offset, length) : 0;
    *end = one ? std::min(*start + 1, length) : length;
    return contents(self, *start, *end);
}

/// GTK before 4.18 announces a change twice: with the real text, and with contents(). This leaves the
/// second. It runs before the handlers of the signal.
gboolean announceOnce(GSignalInvocationHint *, guint, const GValue *given, gpointer) {
    GObject *field = G_OBJECT(g_value_get_object(given));
    gpointer announcer = g_object_get_data(field, kShown) ? g_object_get_data(field, "accessible-text-data") : nullptr;
    if (announcer) g_signal_handlers_disconnect_by_data(field, announcer);
    return TRUE;
}

void pressed(GtkGestureClick *gesture, int, double x, double y, gpointer) {
    GtkWidget *window = gtk_event_controller_get_widget(GTK_EVENT_CONTROLLER(gesture));
    GtkWidget *hit = gtk_widget_pick(window, x, y, GTK_PICK_DEFAULT);
    GtkWidget *peer = RN_IS_VIEW(hit) ? rn_view_get_editable(RN_VIEW(hit)) : nullptr;
    if (!peer) return;
    GtkWidget *field = rn_peer_editor(peer);
    if (gtk_widget_has_focus(field)) return;
    // The other call would select all of the text.
    if (GTK_IS_TEXT(field)) gtk_text_grab_focus_without_selecting(GTK_TEXT(field));
    else gtk_widget_grab_focus(field);
}

} // namespace

void showFields() {
    gpointer kind = g_type_class_ref(GTK_TYPE_TEXT);
    auto *widget = GTK_WIDGET_CLASS(kind);
    rootOf = widget->root;
    widget->root = root;
    auto *text = static_cast<GtkAccessibleTextInterface *>(g_type_interface_peek(kind, GTK_TYPE_ACCESSIBLE_TEXT));
    contentsOf = text->get_contents;
    text->get_contents = contents;
    contentsAtOf = text->get_contents_at;
    text->get_contents_at = contentsAt;
    if (!gtk_check_version(4, 18, 0)) return;
    for (const char *signal : {"insert-text", "delete-text"}) {
        g_signal_add_emission_hook(g_signal_lookup(signal, GTK_TYPE_EDITABLE), 0, announceOnce, nullptr, nullptr);
    }
}

void focusFields(GtkWindow *window) {
    GtkGesture *press = gtk_gesture_click_new();
    g_signal_connect(press, "pressed", G_CALLBACK(pressed), nullptr);
    gtk_widget_add_controller(GTK_WIDGET(window), GTK_EVENT_CONTROLLER(press));
}

} // namespace drover
