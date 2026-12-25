package com.forresttechnologies.drover.react

import android.view.KeyEvent
import org.testng.Assert.assertEquals
import org.testng.annotations.Test

class HardwareKeyboardDispatcherTest {

    @Test
    fun pickerUsesPlainNavigationKeysOnly() {
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_DPAD_DOWN), "ArrowDown")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_DPAD_UP), "ArrowUp")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_ENTER), "Enter")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_NUMPAD_ENTER), "Enter")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_TAB), "Tab")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_ESCAPE), "Escape")
        assertEquals(HardwareKeyboardDispatcher.choice(KeyEvent.KEYCODE_SPACE), null)
    }

    private fun baseInput() = HardwareKeyInput(
        isKeyDown = true,
        isEnter = false,
        isEscape = false,
        isCtrlPressed = false,
        isMetaPressed = false,
        isAltPressed = false,
        isShiftPressed = false,
        isComposing = false,
        repeatCount = 0,
        inMultilineEditor = true,
    )

    @Test
    fun sendsOnCtrlOrMetaEnterInMultilineComposer() {
        assertEquals(
            HardwareKeyboardDispatcher.classify(baseInput().copy(isEnter = true, isCtrlPressed = true)),
            HardwareKeyAction.COMPOSER_SEND,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(baseInput().copy(isEnter = true, isMetaPressed = true)),
            HardwareKeyAction.COMPOSER_SEND,
        )
    }

    @Test
    fun ignoresPlainEnterComposingAndRepeatEvents() {
        assertEquals(
            HardwareKeyboardDispatcher.classify(baseInput().copy(isEnter = true)),
            HardwareKeyAction.NONE,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(
                baseInput().copy(isEnter = true, isCtrlPressed = true, isComposing = true),
            ),
            HardwareKeyAction.NONE,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(
                baseInput().copy(isEnter = true, isCtrlPressed = true, repeatCount = 1),
            ),
            HardwareKeyAction.NONE,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(
                baseInput().copy(isEnter = true, isCtrlPressed = true, isAltPressed = true),
            ),
            HardwareKeyAction.NONE,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(
                baseInput().copy(isEnter = true, isCtrlPressed = true, inMultilineEditor = false),
            ),
            HardwareKeyAction.NONE,
        )
    }

    @Test
    fun dispatchesEscapeOnlyWhenUnmodifiedAndNotComposing() {
        assertEquals(
            HardwareKeyboardDispatcher.classify(baseInput().copy(isEscape = true)),
            HardwareKeyAction.ESCAPE,
        )
        assertEquals(
            HardwareKeyboardDispatcher.classify(baseInput().copy(isEscape = true, isComposing = true)),
            HardwareKeyAction.NONE,
        )
    }
}
