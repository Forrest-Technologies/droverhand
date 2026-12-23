"""Stands in for the login service of the computer, which knows nothing of a session of session.sh.

It answers one question: the screen is not locked. Without an answer a bot may do nothing.
"""

import os

from gi.repository import Gio, GLib

SESSION = """<node><interface name="org.freedesktop.login1.Session">
<property name="LockedHint" type="b" access="read"/>
</interface></node>"""

loop = GLib.MainLoop()
bus = Gio.DBusConnection.new_for_address_sync(
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"],
    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
    None,
    None,
)
bus.connect("closed", lambda *_: loop.quit())
bus.register_object(
    "/org/freedesktop/login1/session/auto",
    Gio.DBusNodeInfo.new_for_xml(SESSION).interfaces[0],
    None,
    lambda *_: GLib.Variant("b", False),
    None,
)
Gio.bus_own_name_on_connection(
    bus, "org.freedesktop.login1", Gio.BusNameOwnerFlags.NONE, None, None
)
loop.run()
