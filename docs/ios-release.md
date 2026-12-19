# iOS and Mac releases

No workflow builds, signs or publishes an Apple app. The release workflow that shipped the earlier client was removed with it. A maintainer releases the shared client from their own Mac with scripts in `client/apple/tools`.

**Distribution is closed today.** Both paths refuse to sign while any license gate is open, starting with the reviews in [pending-reviews.json](../client/apple/notices/pending-reviews.json) under [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). There is no override.

| App | Identity | Command | Details |
| --- | --- | --- | --- |
| iOS, for TestFlight | `ai.droverhand.client` | `release-testflight.sh` | [RELEASE.md](../client/apple/RELEASE.md#sign-and-prepare-an-ipa) |
| Mac, as a notarized DMG | `com.forresttechnologies.drover.client` | `release-catalyst.sh` | [CATALYST.md](../client/apple/CATALYST.md#release-from-a-maintainers-mac) |

To see what is missing, without any credential:

```sh
python3 client/apple/tools/testflight_signing.py gate --build
python3 client/apple/tools/catalyst_signing.py gate --build
```

## What a maintainer needs

1. An explicit App ID for each identity above, and an App Store Connect record for `ai.droverhand.client`. The earlier iOS client used `com.forresttechnologies.drover.client`, so the new one is a separate app. It installs beside the earlier client and does not update it.
2. For iOS, an **Apple Distribution** certificate and an **App Store Connect** provisioning profile that contains it.
3. For the Mac, a **Developer ID Application** certificate and a **Developer ID** provisioning profile that contains it.
4. For Mac notarization, a credential stored with `xcrun notarytool store-credentials`.

Keep certificates and the notary credential in a Keychain. The scripts take a keychain path, an identity fingerprint, a profile path and the name of the notary credential. They never take a password or a key. Replace a certificate and its profile together before either expires.

## What leaves the Mac

- Signing the Mac app contacts Apple's timestamp server.
- Notarization uploads the DMG to Apple. It runs only when you pass the notary credential name.
- Nothing uploads an IPA, publishes a download or writes an update feed. Those steps are manual.
