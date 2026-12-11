# 0044. An Android companion app offers the phone's screen, as a connector of its own

- Status: Proposed in its pull request; supersedes, for Android only, the line of [0038](0038-bots-use-a-persons-own-screen-through-the-connector.md) that phones never offer a screen
- Signing-key choice superseded by [0045](0045-share-the-android-release-signing-key.md)
- Per-app question on a phone superseded by [0046](0046-a-phone-asks-once-before-a-bot-takes-it-over.md)
- "No folders" amended by [0047](0047-a-phone-offers-one-folder-chosen-in-the-system-picker.md): one folder, chosen in Android's picker, and no shell
- Date: 2026-12-10
- Source: [24-android-companion.md](../architecture/24-android-companion.md), issue #1604, under #1517

## Context

ADR 0038 and 0042 give a bot its person's desktop screen through the connector, and keep phones out because app stores limit apps that read the screen or send input. People want the same on the Android phone they carry. Android has one supported way for an app to read and use other apps: an accessibility service, which the person turns on themselves in the system's settings. Putting that in the DroverHand app would put it in every install and in front of every store review.

The owner's requirement is that it is done safely and always with the person's permission, and that the person keeps full control: every question that slows a bot has a setting the person can turn, on the phone, by their own choice.

## Decision

- **A separate app.** The screen on Android is offered by a companion app with its own package, installed beside DroverHand from a file the project publishes on GitHub. The DroverHand app never contains an accessibility service or screen code.
- **A connector of its own.** The companion hosts `Drover.Connector` and pairs like any computer: a one-time code, its own `ConnectorBearer` credential, the same job channel, the same six screen job kinds. The server learns one new word, the platform `android`. The companion does not go through the DroverHand app on the phone.
- **Pairing by the person's own hand first.** The person copies the code that "Add a computer" shows and pastes it into the companion, which shows the account, space and server and asks before anything runs. A hand-over from the DroverHand app on the same phone comes later, with each app checking the other's signing certificate.
- **Structured first, through the accessibility service.** Windows are the service's windows, the tree is the node tree, actions are node actions where an element is named and gestures where a point is. The picture is the service's own `takeScreenshot`, not MediaProjection. Android 11 is the oldest system.
- **Stopping.** One ongoing notification with Stop while the screen is offered, and the person's touch pauses while a bot holds the screen. Only the person resumes.
- **The same limits, and the person's switches.** `ScreenJobs` checks every job on the phone as on a desktop, and what the person may turn off goes through the one mechanism of [0043](0043-a-person-may-loosen-the-screens-safeguards.md), `ScreenChoices`. The companion has three switches, all kept on the phone: "Always allow every app" (off; it turns off asking before each app), "Let bots into password and money apps" (off; it turns off the refused apps), and "Pause when I touch the screen" (on; the companion's own). On Android, turning the refused apps off lifts only the apps that keep secrets or money. No switch lets a bot into the system's settings or interface, a shell, or DroverHand and the companion themselves, and none lets it type into a password field. The companion has no switch for the refused keys and text, so those stay refused on a phone.
- **Its own signing key, released on GitHub only.** Built by the job that builds the DroverHand APK. Signed with a key that is not the app's. Published as a release asset with its SHA-256. Never submitted to an app store, and it does not claim to be an accessibility tool.

## Alternatives considered

- **Through the DroverHand app.** The companion would give its screen to the app, and the app would be the connector. The app everybody installs would then carry the connector and a private channel to a screen driver; the two apps would need their own protocol and a way to trust each other for every action, not once at pairing; and Android stops the app's process when it is not in front, while it keeps an enabled accessibility service bound. More code, a larger thing to trust, and it works less often.
- **The service inside the DroverHand app.** One install. But every person's app would declare an accessibility service, a store would judge the whole app by it, and "the normal app never includes this code" is the owner's rule.
- **MediaProjection for the picture, as issue 1604 first said.** It asks its question every session, Android gives no way to answer it once, so it is the one prompt the person could never switch off; it needs a foreground service of its own kind; and it shows no more than `takeScreenshot`, which leaves secure windows black as well. The service's picture needs Android 11, which costs phones older than that.
- **A hand-over by intent as the only way to pair.** Nothing to copy, but a package name can be claimed by any app installed first, so it is safe only with certificates checked on both sides, and it needs a new card in the DroverHand app. It follows; the pasted code works with every client today.
- **Pause at any touch, with no switch.** Safest, but a person who watches a bot and scrolls beside it would pause it each time. The notification's Stop has no switch.
- **A switch for settings too, as a desktop has.** On a phone the system's settings hold the accessibility service's own switch, and the system's interface holds the notification with Stop and the per-app question. A bot let into either can turn off what holds it or answer for its person, so on Android those refusals are not ones a switch lifts.
- **Two switches of the companion's own in `ScreenJobs`, beside 0043's.** Two mechanisms for one choice, which would drift. The companion sets `ScreenChoices`, and `ScreenLimits` says which refused apps a system lets a person turn off.
- **ADB over Wi-Fi.** Needs developer options and a computer or a pairing dance on the phone, and acts with shell rights that pass by every check an accessibility service is under. Left out; the issue names it as optional.

## Consequences

Bots can work in the apps on a person's Android phone, with the tools, grants and approval a desktop has, and the server barely changes. An accessibility service is the widest permission Android gives an app: a fault in the companion, or a model misled by what a screen shows, acts in the person's apps. The per-app yes, the refusals, the secure-field rule, the point check and Stop bound that, and each switch that loosens one is the person's own and off by default. Pictures of a phone go to the bot's model provider, as a desktop's do. Installing from a file means Android's restricted-settings step on Android 13 and later, no accessibility under Advanced Protection, and no automatic updates until the companion checks for them itself. Two signing keys are kept instead of one. A phone's keys are few, so a bot is told which it has. The companion's Android code is checked on a phone by hand, since CI has no device for it.

## Reopen when

Android removes or narrows accessibility services for apps installed from a file, `takeScreenshot` stops being enough for models to work from, a person needs the phone's screen while its service's process is not running, or a store's rules change so the service could live in the DroverHand app.
