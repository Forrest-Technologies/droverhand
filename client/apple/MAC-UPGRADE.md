# Mac Catalyst upgrade from the released macOS client

This note records why a Mac Catalyst build cannot restore a sign-in left by the released Uno macOS desktop client, and the rollout that keeps iOS, sign-out, and origin isolation intact.

The inspection used only repository source, public platform documentation, and fake-data tests. It did not read a person's Keychain, UserDefaults, or Uno settings file, and it did not trigger a Keychain dialog.

## Identities

| Client | Bundle identifier | Role |
| --- | --- | --- |
| Released Uno iOS and macOS desktop | `com.forresttechnologies.drover.client` | Current production registration |
| Apple development host | `ai.droverhand.client.dev` | Side-by-side development install |
| Unsigned Apple staging candidate | `ai.droverhand.client` | Opt-in TestFlight packaging identity |

A Catalyst production candidate that replaces the released Mac app would use `com.forresttechnologies.drover.client`. The current Apple host does not ship that identifier. The iOS upgrade helper still keys off `ai.droverhand.client` and stays unchanged.

## What the released macOS desktop client stores

The desktop head is `net11.0-desktop`. Uno 7 has no Mac Catalyst head.

**Server pointer.** `ServerAddress` writes `drover.server` through `Preferences.Default`, which is Uno `ApplicationData.Current.LocalSettings`. The value is the HTTPS origin's absolute URI, including the trailing slash. On Skia desktop, Uno stores LocalSettings in `Settings/Local.dat` under the app-specific folder beneath `Environment.SpecialFolder.LocalApplicationData`. On macOS that root is the user's Application Support folder. The subfolder comes from the generated package publisher and identity (`ApplicationPublisher` is `Drover`). This host does not open that file.

**Refresh credential.** `NativeSession` stores the refresh token under `drover.native.refresh:<origin.AbsoluteUri>`. `SystemSecrets` writes each key as its own login Keychain item through Microsoft.Identity.Client.Extensions.Msal 4.92.0 `WithMacKeyChain("Drover", key)`. The service name is `Drover`. The account name is the refresh key. MSAL writes with the file-based Keychain APIs (`SecKeychainAddGenericPassword`) and reads with `SecItemCopyMatching` without `kSecUseDataProtectionKeychain`. [Architecture 18](../../docs/architecture/18-native-client.md) describes this store as the login Keychain on macOS.

**Sign-out and origin isolation.** Signing out removes that origin's refresh item. Choosing another server removes `drover.server` and keeps refresh items for other origins, so a later return can restore the matching server. A leftover refresh item without the matching pointer is not a signed-in session.

The released macOS package is unsandboxed. Its signing entitlements allow JIT and audio input only.

## What the Apple Catalyst host stores

`Keychain.mm` uses the bundle identifier as the Keychain service and `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`. The shared React session stores `drover.native.origin` without a trailing slash and `drover.native.refresh:<origin>/`. Development Catalyst builds keep the toolchain linker signature and no Keychain entitlements, so missing entitlements keep the store session-only.

Apple TN3137: Mac Catalyst apps can use only the data protection Keychain. The login Keychain is a different implementation with a different access-control model. A Catalyst `SecItemCopyMatching` query does not see file-based login Keychain items.

## Why automatic continuity is not safe

A Catalyst process with identity `com.forresttechnologies.drover.client` still cannot restore the Uno desktop session:

1. The refresh token lives in the login Keychain under service `Drover`. Catalyst can read only the data protection Keychain, and this host queries service = bundle identifier.
2. Reading a login Keychain item created by another binary can show a Keychain access dialog. That dialog is out of bounds for this host.
3. The server pointer lives in Uno `Local.dat`, not in `NSUserDefaults`. The iOS upgrade helper reads standard UserDefaults `drover.server`, which is the earlier Apple host path, not the Uno desktop path.
4. A sandboxed Catalyst app cannot treat another app's Application Support folder as its own container.
5. Copying a refresh token without the matching pointer, or adopting a leftover pointer after sign-out, would break origin isolation.

The same-bundle replacement of the Uno app does not move those items into the Catalyst data protection Keychain.

## What this host does

On Mac Catalyst, `Bridge.mm` returns the modern Keychain origin and does not call the upgrade helper. `DroverUpgradeHostStore` refuses legacy reads and pointer clears. Fake-data tests prove that a Catalyst store never reads a matching pointer or refresh credential, never writes `drover.native.origin` from that state, and never clears the leftover pointer on sign-out.

iOS keeps the existing production helper: only `ai.droverhand.client` may copy a matching UserDefaults pointer into Keychain when that exact refresh credential is still present. A development identity never migrates. Sign-out and a scoped `drover.native.` clear still drop the obsolete iOS pointer.

## Safe rollout

1. Keep the released Uno macOS client available until maintainers accept a Catalyst comparison.
2. Ship Catalyst only after Keychain entitlements persist a modern sign-in across relaunch. An unsigned or entitlement-free Catalyst build stays session-only.
3. First launch of a Catalyst replacement starts signed out. The person chooses the server and signs in again. Do not scan the login Keychain, do not open `Local.dat`, and do not ask for Keychain access to the Uno items.
4. Leave leftover Uno login Keychain items and `Local.dat` in place. Removing them from Catalyst would require file-based Keychain access or a path outside the Catalyst container.
5. Keep iOS production registration and the iOS upgrade helper on their current identities until the iOS parity work says otherwise.
6. After a Catalyst sign-in, origin changes and sign-out continue to use only the Catalyst data protection Keychain keys for that origin.

## What was not checked

- No read of a real login Keychain item, UserDefaults domain, or `Local.dat`.
- No Catalyst launch, device install, signing, or Keychain dialog.
- No change to packaging scripts, workflows, or the development identifier.
