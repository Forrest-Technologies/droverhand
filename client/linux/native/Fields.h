#pragma once

namespace drover {

/// Shows text fields to assistive technology, but never what a hidden one holds. Call it once on the
/// thread of the window, before the first field exists.
void showFields();

} // namespace drover
