"""Fixed sentences the computer tells a bot or its person.

Ported word for word from ScreenJobs.cs, AllowedApps.cs, DriverStore.cs, CuaDriverScreen.cs,
ScreenPlatform.cs, ScreenNotifications.cs and ClipboardText.cs in dotnet-final.
"""

from __future__ import annotations

from typing import Final

NO_SCREEN_SENTENCE: Final = (
    "This computer does not offer its screen. Its person can turn on Screen under Computers in "
    "the DroverHand app there, then start sharing."
)
ROUTINE_SENTENCE: Final = (
    "A routine cannot use this computer's screen, because nobody may be at the computer."
)
TAKEN_BACK_SENTENCE: Final = "The person took the screen back. Ask them before you try again."
INCOMPLETE_SENTENCE: Final = "The job came without what it needs."
NOT_LISTED_SENTENCE: Final = (
    "That window is not in the last list of windows. List the windows again, then use an id "
    "from the list."
)
NO_PICTURE_YET_SENTENCE: Final = (
    "Look at that window first: x and y are in the pixels of its last picture."
)
UNKNOWN_KEY_SENTENCE: Final = (
    "One of those keys is not a key this computer presses. Use the names the key tool lists, "
    "in lower case."
)
BAD_PICTURE_SENTENCE: Final = "The screen gave no picture that can be sent. Try again."
FAILED_SENTENCE: Final = "The screen could not do that."
QUEUE_TIME_SENTENCE: Final = "The steps took too long together, so the rest were not done."
LOCKED_QUEUE_SENTENCE: Final = "The computer was locked, so the rest of the steps were not done."
UNNAMED_BOT: Final = "A bot"
TREE_CUT_LINE: Final = "(The rest of the tree was left out.)"
NO_TREE_SENTENCE: Final = "No accessibility tree was available. Use local_look with a picture."
REFUSED_KEYS_SENTENCE: Final = (
    "That key combination is refused on this computer: it locks the screen, ends the session, "
    "opens a place to run commands, or deletes for good."
)
REFUSED_TEXT_SENTENCE: Final = (
    "That text is refused on this computer: it has the shape of a command that destroys data "
    "or runs a download. If the person wants it, they type it themselves."
)
SECURE_FIELD_SENTENCE: Final = (
    "That is a password field, and a bot never types into one. Ask the person to type it on "
    "their own screen, then continue."
)
SECURE_MENU_SENTENCE: Final = (
    "A password field may have the keyboard in that window, and a menu item can put text in it. "
    "Click in another field first, or ask the person to finish with the password."
)
WINDOWS_SECURE_MENU_SENTENCE: Final = (
    "That window shows a password field, or not all of it could be read, and a menu item can put "
    "text in such a field. Click what you need in the window, or ask the person to use the menu."
)
UNKNOWN_FIELD_SENTENCE: Final = (
    "This computer cannot tell whether that is a password field, so nothing is typed there. "
    "Look at the window again and name an element from its tree, or ask the person to type it."
)
SAME_FIELDS_SENTENCE: Final = (
    "Several fields of that program look the same, so this computer cannot tell which one is "
    "meant. Click the field, then type without naming an element."
)
LEFT_IN_FIELD_SENTENCE: Final = (
    "That field hides its text, and a bot never types into such a field. Some of what was typed can "
    "still be in it. Ask the person to clear that field and to type it on their own screen."
)
CHANGED_TEXT_SENTENCE: Final = (
    "The field did not take that text as it was, so it can hold only a part of it. Look at the "
    "window to see what the field holds before you type more."
)
NO_MARKS_SENTENCE: Final = "This computer cannot show marks on its screen."
MARK_NOT_THERE_SENTENCE: Final = (
    "This computer cannot tell where that is in the window now. Look at the window again, then give x "
    "and y from its picture."
)
MARK_PASSWORD_SENTENCE: Final = "Bots cannot mark a password field."  # noqa: S105 - a sentence, not a value
MARK_COVERED_SENTENCE: Final = (
    "Another window covers that place, so the person would not see the mark there. Ask them to bring "
    "the window to the front, then show the marks again."
)
CURSOR_STAYED_SENTENCE: Final = (
    "That text is in the field, but the cursor stayed in front of it. Press End before you type "
    "more there."
)
UNSURE_TYPING_SENTENCE: Final = (
    "The text was sent, but this computer could not check what became of it. Look at the window "
    "before you type again, so that nothing is typed twice."
)
UNIDENTIFIED_APP_SENTENCE: Final = (
    "This computer could not tell which app that window belongs to, so no bot is let into it."
)
DIRECTION_SENTENCE: Final = "The direction is up, down, left or right."
QUEUE_MIX_SENTENCE: Final = (
    "A queue acts by points in a picture or by the window's tree, not both. Send them as two "
    "queues."
)
TOUCH_SENTENCE: Final = (
    "A touch is 1 to 5 fingers, each through 1 to 16 places, and lasts at most 30 seconds. "
    "Only a touch of one finger holds still first."
)
OPEN_WHAT_SENTENCE: Final = (
    "Give app, the name of an app as the computer shows it, or link, a web link. Not both."
)
WEB_LINK_SENTENCE: Final = "The link is a web link that starts with https:// or http://."
PHONE_CLIPBOARD_SENTENCE: Final = (
    "Android lets only the app in front, or the keyboard, read the clipboard, so this phone "
    "cannot give a bot what it holds. Ask the person to paste it into the conversation."
)
EMPTY_CLIPBOARD_SENTENCE: Final = "The clipboard holds no text."
CLIPBOARD_WRITTEN_SENTENCE: Final = "The text is on the clipboard."
CLIPBOARD_DISALLOWED_SENTENCE: Final = (
    "The clipboard text looks like a secret, such as a password or a key, so it is not passed "
    "to or from a bot. Ask the person to paste it themselves."
)
NO_CLIPBOARD_SENTENCE: Final = "This computer's screen has no clipboard a bot may use."
NO_TOUCH_SENTENCE: Final = (
    "This computer's screen takes no touches. Use a click, a key or a scroll."
)
ONLY_A_DRAG_SENTENCE: Final = (
    "This computer has a mouse and no touch screen. It can drag from one place straight to another, "
    "for at most 2 seconds. Use a scroll to move through a list or a page."
)
FILLED_LINE_SENTENCE: Final = (
    "That line already holds text, and typing there would replace it. Click in the line first, "
    "then type without naming an element."
)
NO_MENU_ITEM_SENTENCE: Final = "No menu item has that name."
NO_CHOICE_SENTENCE: Final = "That is not one of the choices."
NO_HELD_KEYS_SENTENCE: Final = "This computer's screen cannot hold keys during a click."
HELD_KEYS_SENTENCE: Final = (
    "The keys to hold during a click are alt, ctrl and shift, and super except on Windows."
)
WINDOWS_HELD_KEYS_SENTENCE: Final = (
    "The keys to hold during a click on Windows are alt, ctrl and shift."
)
NO_WINDOWS_MENU_ITEM_SENTENCE: Final = (
    "No menu item has that name, or it cannot be used now. Look at the window for the names in its "
    "menu bar. A program that draws its own menu needs clicks instead."
)
NO_MENU_SENTENCE: Final = "This computer gives a bot no menu bar. Use a click or a key."
MENU_PATH_SENTENCE: Final = (
    "A menu item is 2 to 8 names, from the menu in the bar to the item itself, such as File and "
    "Save."
)
OPENS_A_MENU_SENTENCE: Final = (
    "That name opens another menu. Add the name of the item to choose in it."
)
OPENS_NO_MENU_SENTENCE: Final = (
    "One of the names on the way is an item that opens no menu. Nothing was chosen."
)
REFUSED_MENU_SENTENCE: Final = (
    "That menu item is refused on this computer. Refused are the Apple menu, the services, and "
    "items that delete for good or clear a history."
)
NOT_THERE_SENTENCE: Final = (
    "That is not where the last look found it. It may be scrolled out of view or covered. "
    "Scroll to it and look again, or give its place in a picture of the window."
)
NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE: Final = (
    "Only an Android phone or tablet lets a bot read its notifications. This computer does not."
)
NOTIFICATION_HIDDEN_SENTENCE: Final = "Hidden: it looks like a code or a secret."
STALE_ELEMENT_SENTENCE: Final = (
    "That element is from an earlier look. Look at the window again and name an element from "
    "its tree."
)
DRIVER_NOT_DONE_SENTENCE: Final = (
    "The screen did not do that. Look at the window again, then try once more."
)
DRIVER_UNKNOWN_KEY_SENTENCE: Final = "This computer's screen cannot press one of those keys."
DRIVER_OPEN_REFUSED_SENTENCE: Final = (
    "This computer cannot say which program an app's name or a link would start, so a bot "
    "cannot open one. Open it from the windows instead: a click on its icon, or a key such as "
    "super."
)
CLIPBOARD_UNAVAILABLE_SENTENCE: Final = (
    "This computer's clipboard could not be used. Try again, or ask the person to copy it "
    "themselves."
)
DRIVER_START_FAILED_SENTENCE: Final = (
    "This computer's screen could not be started. Try again. If that does not help, restart this "
    "computer."
)
DRIVER_FETCH_FAILED_SENTENCE: Final = (
    "The screen component could not be downloaded. Check this computer's connection, then try "
    "again. The download does not use a proxy, so it does not work on a network that needs one."
)
DRIVER_NOT_SAVED_SENTENCE: Final = (
    "The screen component could not be saved. Check that this computer has free space and that its "
    "antivirus software allows DroverHand, then try again."
)
DRIVER_BLOCKED_SENTENCE: Final = (
    "This computer did not let the screen component start. Allow DroverHand in its antivirus "
    "software, then try again."
)
MACOS_TOO_OLD_SENTENCE: Final = "Sharing this screen needs macOS 14.4 or later."
DRIVER_WRONG_FILE_SENTENCE: Final = (
    "The screen component was changed or removed after its download, so it was not started. "
    "Antivirus software can do that. Allow DroverHand there, then try again."
)
DRIVER_NOT_CONFIRMED_SENTENCE: Final = (
    "DroverHand could not confirm the screen driver's identity, so screen sharing did not start. "
    "Try again."
)
ELEVATED_SENTENCE: Final = "That window runs as administrator, so a bot cannot use it."
NO_TREE_AVAILABLE_SENTENCE: Final = (
    "No accessibility tree was available. Use local_look with a picture."
)
SCREEN_LOCKED_REPEAT_SENTENCE: Final = "The screen locked. Look again before continuing."
# What stands in the way of sharing this screen. The app shows it before anyone starts.
NO_SESSION_SENTENCE: Final = (
    "DroverHand found no desktop session here, so there is no screen for a bot to use. Open "
    "DroverHand from your own desktop."
)
WINDOWS_SERVICE_SENTENCE: Final = (
    "DroverHand runs outside your Windows desktop, as a service does. Close it, then open it from "
    "the Start menu."
)
PROTECTED_FOLDER_SENTENCE: Final = (
    "Windows protects the folder of the screen component. Remove DroverHand, then install it with "
    "its own installer."
)
WAYLAND_SENTENCE: Final = (
    "Your desktop uses Wayland, which does not let apps control other windows yet. Sign out, choose "
    "an X11 session at sign-in, then open DroverHand again. You can still share folders."
)
ACCESSIBILITY_OFF_SENTENCE: Final = (
    "A bot reads windows through your desktop's accessibility service, which is off."
)
ACCESSIBILITY_MISSING_SENTENCE: Final = (
    "The accessibility service (AT-SPI) is not installed. "
    "Install at-spi2-core with your system's packages, then sign in again."
)
SCREEN_LOCKED_SENTENCE: Final = "This computer is locked. Unlock it to share its screen."
LOCK_NOT_KNOWN_SENTENCE: Final = (
    "Your desktop does not say whether it is locked, so a bot cannot use its screen. Sign out, then "
    "sign in again on your system's sign-in screen. You can still share folders."
)
UNSIGNED_BUILD_SENTENCE: Final = (
    "This build of DroverHand is not signed, so macOS does not keep its permissions. Install a "
    "signed build to share the screen."
)
MAC_SESSION_SENTENCE: Final = (
    "This Mac is locked or another person is using it. Sign in to its desktop, then start sharing."
)
NO_SCREEN_SUPPORT_SENTENCE: Final = (
    "DroverHand cannot share the screen of this kind of computer. You can still share folders."
)


def libraries_sentence(names: str) -> str:
    return (
        f"The screen component needs {names}, which this computer does not have. "
        "Install it with your system's packages."
    )


def in_use_sentence(computer: str, bot: str, idle_seconds: int) -> str:
    return (
        f"{computer}'s screen is in use by {bot} in another conversation. It is free again "
        f"{idle_seconds} seconds after that conversation's last action, or at once when its "
        f"person presses Pause and then Resume on {computer}."
    )


def paused_sentence(person: str, computer: str) -> str:
    return f"{person} paused the screen of {computer}."


def locked_sentence(computer: str) -> str:
    return f"{computer} is locked."


def background_sentence(app: str) -> str:
    return f"{app} cannot be used in the background."


def opened_sentence(app: str) -> str:
    return f"{app} is open. List the windows again to use it."


def needs_yes_sentence(bot: str, app: str) -> str:
    return f"{bot} needs your yes to use {app}."


def not_allowed_sentence(person: str, app: str) -> str:
    return f"{person} did not allow {app} in this conversation."


def cannot_ask_sentence(app: str) -> str:
    return f"{app} needs its person's yes, and this computer has no way to ask for it yet."


def refused_app_sentence(app: str) -> str:
    return f"Bots are never let into {app} on this computer. Ask the person to do that part themselves."


def whole_screen_sentence(app: str) -> str:
    return (
        f"The whole screen is not pictured while {app} is open, because what it shows is never "
        "sent to a bot. Look at one window instead."
    )


def phone_blocked_window_sentence(app: str) -> str:
    return (
        f"Bots are never let into {app} on this phone. This applies only to that window.\n"
        'Home works here. If offered, use local_key with this window and keys ["super"], '
        "then local_windows.\n"
        "Read the launcher's dock with local_look, or use local_open by app name if available."
    )
