# 0047. A phone offers one folder, chosen in Android's own folder picker, and no shell

- Status: Proposed in its pull request; amends [0044](0044-an-android-companion-offers-the-phones-screen.md), whose companion "offers no folders and no agents"
- Date: 2026-12-11
- Source: [24-android-companion.md](../architecture/24-android-companion.md), issue #1654, under #1517

## Context

ADR 0044 gave the Android companion a screen and nothing else, so on a phone `local.read_file`, `local.write_file` and `local.list_files` answered "No folder is offered on this computer", and so did `local.run`. Testing asked for at least the Downloads folder. A computer offers a folder as a path that `FolderGuard` resolves, but Android hands an app no path to shared storage: since Android 10 an app reaches a person's files through a permission for one folder the person picks (scoped storage), or through all-files access, which is the widest storage permission Android has and is not meant for an app that only needs some files.

## Decision

- **One folder, chosen in the system's folder picker.** The companion offers at most one folder. The person presses "Choose folder" on the companion's screen, which opens Android's own picker (`ACTION_OPEN_DOCUMENT_TREE`). The companion keeps the permission Android grants for exactly that folder (`takePersistableUriPermission`) and nothing wider. It asks for no storage permission in its manifest, and the picker is the only way it is given a folder.
- **What a bot reaches.** The three file tools list, read and write inside that folder and nowhere else. Jobs name paths relative to the folder, written with `/`, and may begin with the folder's own name, as a listing shows it. `FolderTreePath` refuses, before anything is looked up, a path that starts at a root, holds `..`, a backslash, a control character or an empty name. Each name is then found among the entries Android lists for the folder above, so a name can only reach what the pick contains. The limits are a computer's: one mebibyte a file, 1000 entries a folder.
- **No folder, and where to offer one.** With none offered each file tool answers "No folder is offered on this computer. On this phone, open the DroverHand Companion app and press Choose folder." The person can choose another folder, or stop offering it, from the same screen. Android's own settings can also revoke it, and the companion then offers none.
- **No shell on Android.** `local.run` and `local.agent` on a phone answer in words that a shell is not offered. A file folder does not change that: a command runs as the person and is not confined to a folder, which a scoped permission cannot express.
- **The seam.** The connector owns a small interface, `IFolderTree`, for "find, list, read and write the names below the offered folder", with the path rules and the file jobs in `Drover.Connector` where tests reach them. The companion implements it over Android's document provider; tests implement it in memory, as `IScreen` is implemented. A computer's own paths stay with `FolderGuard`, unchanged.
- **Same server, same approval.** The phone reports its one folder in its state as any computer reports its folders (the name, twice: the address of the tree is never sent). The server, the folder approval once per conversation, grants and the tools are unchanged.

## Alternatives considered

- **All-files access (`MANAGE_EXTERNAL_STORAGE`).** Lets `FolderGuard` work on real paths and lets a person offer Downloads itself, but gives the companion every file on shared storage, so a fault in it or a misled model reaches far past the folder the person meant. Android's store rules restrict it to a few kinds of app; this one is not released through a store, but the permission would still be the largest one a person is asked to grant for a convenience. Rejected.
- **A path-based `FolderGuard` over the picker's address.** The picker returns a content address, not a file path, and what is behind it need not be a file system. Mapping it to a path guesses at an internal format and invites a path that escapes. Rejected for names found one at a time among what the system lists.
- **No interface: the companion's own folder jobs.** Android's types do not compile outside the phone's build, so the path rules and the jobs could be checked only on a phone. The seam is what lets the logic be tested here, the way `IScreen` does for the screen. It has one real implementation and one in tests, and the desktop does not use it; that is accepted because the alternative leaves the security rules untested.
- **Several folders.** More to choose, more to revoke, and the person's complaint was one folder. A second one is a later decision.
- **A shell confined to the folder.** Not possible: a command's reach is the person's, so offering it would say something the permission does not hold.

## Consequences

A bot can work on files in one folder of a phone with the same tools as on a computer, and the permission behind it is Android's own, narrow, visible in the system's settings, and revocable there. Android 11 and later does not let an app be given the Downloads folder itself, nor the root of storage; the person chooses a folder inside Downloads (the picker can make one) or any other folder, and the companion says so on its screen. The files work while the phone's connector runs, which today needs every step that the screen needs (paired, notifications allowed, the accessibility service on); a person who wants only files still takes those steps. Android's code for the folder is checked on a phone by hand, since CI has no device for it.

## Reopen when

People need Downloads itself and not a folder in it, or more than one folder, or the files without the screen's steps; or Android changes what the picker may be given. Then decide whether the wider permission or a connector that runs without the accessibility service is worth what it costs.
