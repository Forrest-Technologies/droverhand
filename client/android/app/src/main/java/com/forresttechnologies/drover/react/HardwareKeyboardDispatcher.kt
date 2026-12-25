package com.forresttechnologies.drover.react

import android.view.KeyEvent

/**
 * Pure hardware keyboard decision rules matching client/src/typing.ts (`sendGesture`):
 * - Ctrl+Enter or Meta+Enter (non-composing, non-repeat, key-down, no Alt) triggers composer send.
 * - Plain Enter inserts a newline in multiline composers and is never intercepted.
 * - Escape (non-composing, non-repeat, key-down) notifies JS overlays/dismissible state.
 */
enum class HardwareKeyAction {
    NONE,
    COMPOSER_SEND,
    ESCAPE,
}

data class HardwareKeyInput(
    val isKeyDown: Boolean,
    val isEnter: Boolean,
    val isEscape: Boolean,
    val isCtrlPressed: Boolean,
    val isMetaPressed: Boolean,
    val isAltPressed: Boolean,
    val isShiftPressed: Boolean,
    val isComposing: Boolean,
    val repeatCount: Int,
    val inMultilineEditor: Boolean,
)

object HardwareKeyboardDispatcher {
    fun choice(code: Int): String? = when (code) {
        KeyEvent.KEYCODE_DPAD_DOWN -> "ArrowDown"
        KeyEvent.KEYCODE_DPAD_UP -> "ArrowUp"
        KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER -> "Enter"
        KeyEvent.KEYCODE_TAB -> "Tab"
        KeyEvent.KEYCODE_ESCAPE -> "Escape"
        else -> null
    }

    fun classify(input: HardwareKeyInput): HardwareKeyAction {
        if (!input.isKeyDown || input.repeatCount > 0 || input.isComposing) {
            return HardwareKeyAction.NONE
        }
        if (input.isEscape && !input.isCtrlPressed && !input.isMetaPressed && !input.isAltPressed) {
            return HardwareKeyAction.ESCAPE
        }
        if (input.isEnter &&
            input.inMultilineEditor &&
            (input.isCtrlPressed || input.isMetaPressed) &&
            !input.isAltPressed &&
            !input.isShiftPressed
        ) {
            return HardwareKeyAction.COMPOSER_SEND
        }
        return HardwareKeyAction.NONE
    }
}
