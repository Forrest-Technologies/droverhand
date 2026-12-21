# DroverHand Companion for Windows

Choose x64 for Intel or AMD PCs, or ARM64 for Windows on Arm. Extract the **entire ZIP** to a folder only you can write to and open DroverHand.exe. The portable preview includes Python and the graphical runtime. These local builds are unsigned.

## Pair and share

1. In DroverHand, open **Computers** and select **Add a computer**. Enter your server address and one-time code in the companion. Use HTTPS for a public server or HTTP on loopback. The connector blocks private network addresses other than loopback.
2. Check the account, space and server. Pairing alone grants no access. Choose allowed bots in Computers.
3. Choose screen access or a folder and select **Start session**. Screen access downloads the pinned driver on first use. Enable mouse and keyboard control separately. Review requests in the companion and choose **Allow once**, **Deny** or **Allow app for this session**. The last choice covers that app for all permitted bots until the session stops. Whole-screen requests cannot be remembered.
4. **Pause screen** pauses screen work only. **Stop session** or closing the window ends sharing. Use **Minimize to taskbar** to keep the session running. An approval changes the window title without restoring the window. **Unpair computer** removes the pairing. If the server is offline, remove the record in Computers as well.

**Folder sharing allows programs to run as your Windows user.** File operations check that paths stay inside the offered folder. A command can reach other data available to your account. Leave the folder empty for screen-only sessions.

The companion keeps its pairing in a user-restricted file under %LOCALAPPDATA%\DroverHand\Companion. It does not use the CLI pairing. Only one companion runs per Windows session. No service, startup entry or background tray process is installed.

## Build and test

Use Visual Studio 2022 with the Windows SDK and MSVC toolset for the target architecture, uv, and full CPython 3.13 for that architecture including Tcl/Tk, headers and libraries. The build runs the target distribution, so build ARM64 on an Arm PC.

Run from this folder in PowerShell, substituting the paths to the corresponding interpreters.

~~~powershell
.\build.cmd x64 C:\Python313-x64\python.exe
.\build.cmd arm64 "$env:LOCALAPPDATA\Programs\Python\Python313-arm64\python.exe"
~~~

Each build stages a fresh runtime and installs connector dependencies using wheel hashes from the backend lockfile. The isolated tests run against a temporary local HTTP server before the ZIP is written under dist. They exercise keyboard pairing, refusal, folder access, traversal rejection, pointer stop and unpairing.

Set TEST_WINDOWS_DRIVER to 1 before building to also fetch and verify the pinned driver for that architecture, offer display dimensions to the test server, pause, resume and shut down. This requires an interactive Windows session. The check does not capture the display or send desktop input. Test with a real server and a dedicated Windows account before relying on live bot control.
