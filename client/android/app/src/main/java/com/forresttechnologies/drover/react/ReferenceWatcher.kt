package com.forresttechnologies.drover.react

import android.text.Editable
import android.text.TextWatcher

/** Paste collapses Android's selection before replacing it. Report the actual old range
 * before React Native diffs the text, including when the pasted words are identical.
 * ReactEditText excludes writes from JS. Inserts and deletions use the ordinary events. */
class ReferenceWatcher(private val replaced: (Int, Int) -> Unit) : TextWatcher {
    override fun beforeTextChanged(s: CharSequence, start: Int, count: Int, after: Int) {
        if (count > 0 && after > 0) replaced(start, start + count)
    }

    override fun onTextChanged(s: CharSequence, start: Int, before: Int, count: Int) = Unit
    override fun afterTextChanged(s: Editable?) = Unit
}
