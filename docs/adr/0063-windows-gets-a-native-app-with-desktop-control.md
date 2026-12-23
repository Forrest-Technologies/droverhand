# 0063. Windows gets a native app with desktop control inside it

- Status: Accepted
- Date: 2026-12-22
- Source: Owner decision on [issue 1996](https://github.com/Forrest-Technologies/droverhand/issues/1996)
- Amends [0058](0058-droverhand-is-react-clients-and-a-python-server.md), which removed the last Windows app without a replacement. Extends [0053](0053-shared-react-client.md), [0038](0038-bots-use-a-persons-own-screen-through-the-connector.md) and [0042](0042-the-screen-runs-through-a-pinned-driver.md).

## Context

Windows had the browser client and a separate companion program for desktop control. The owner wants the same app as on macOS, Android and iOS, drawn with native controls, for x64 and ARM64, with desktop control in it.

React Native for Windows follows React Native by months. Its newest stable release, 0.85, accepts React Native 0.85 and React 19.2.3 only. The other apps use React Native 0.88 and React 19.3.

A web view would avoid that gap, but the owner rejected web views for device apps. Moving every app back to 0.85 would undo the pins that the Apple and Android hosts are built on.

## Decision

- `client/windows` is a React Native for Windows app with its own `package.json` and lockfile. It pins React Native 0.85.3 and React 19.2.3. It draws the same `client/src` screens as every other app.
- Shared source must typecheck and bundle against both sets of versions. The Windows build checks this on every change to `client/`.
- The Windows modules follow the contracts that the Apple host already defines, so shared code has one set of host ports.
- Desktop control is part of the app. A separate process, `DroverHandDesktop.exe`, runs the Python connector and screen host, because that code and its pinned driver are Python. The app starts it, talks to it over inherited pipes, and ends it. A person never sees or installs it separately.
- Sharing is attended. Every session starts with nothing shared, and signing out or closing the app stops it.
- Every Windows release holds the x64 and the ARM64 installer. The release job publishes neither when one fails.

## Consequences

- Windows stays on an older React Native until a compatible release exists. A shared screen cannot use an API that 0.85 lacks.
- The app ships its own Python for desktop control, which adds to its size.
- The Windows App SDK comes under Microsoft's own terms. [05-dependencies](../architecture/05-dependencies.md#windows-app-clientwindows) records that review.
- No push channel for Windows exists yet, so notifications arrive only while the app runs. A person who turns them on keeps the app running beside the clock after its window closes, and it starts with Windows. Quitting it there ends the notifications until the app starts again, by hand or at the next sign-in to Windows.
- The standalone Windows companion is removed. An existing pairing carries over.
- Linux has no app. That decision stays open.
