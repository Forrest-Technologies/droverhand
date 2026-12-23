#pragma once

#include <gtk/gtk.h>

namespace drover {

/// Shows text fields to assistive technology, but never what a hidden one holds. Call it once on the
/// thread of the window, before the first field exists.
void showFields();

/// Gives a field the focus for a press between its edge and its text.
void focusFields(GtkWindow *window);

} // namespace drover
