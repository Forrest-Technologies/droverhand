# 0076. The direct Android APK is signed with the Play upload key

- Status: Accepted
- Date: 2027-01-01
- Supplements [0045](0045-share-the-android-release-signing-key.md). It does not replace it.
- Source: [Issue 2263](https://github.com/Forrest-Technologies/droverhand/issues/2263). Steven Forrest asked for the non-Play, Play and companion APKs in every Android release.

## Context

Each merge to `develop` builds a bundle for Google Play and a release APK from the same source, both signed with the Play upload key. Play signs the APK it generates with its own app signing key. Until now only the Play-signed APK was published on GitHub.

## Decision

Every Android prerelease publishes three APKs, each with a SHA-256 checksum. The direct APK is the upload-key-signed `app-release.apk` that the bundle is built beside. The Play APK keeps the Play app signing key. The companion keeps the release key of ADR 0045. The [Android README](../../client/android/README.md#public-android-prerelease) describes the workflow.

## Alternatives considered

- Sign the direct APK with the ADR 0045 release key. It adds a second signing pass and a third certificate for the same package.
- Publish only the Play-signed APK. It leaves no build that is independent of Play.

## Consequences

- The upload certificate is now a long-lived public update identity for direct installs. It is no longer only a credential between the maintainer and Play.
- `ai.droverhand.client` exists under two certificate sets. Android will not update a Play-signed install with the direct APK, or the reverse. Switching means uninstalling first.
- If Google resets the upload key, people who installed the direct APK are stranded unless a signing-lineage rotation is shipped. That rotation needs the old key.
- The key exists only as a secret of the `android-play-internal` environment. Only the certificate is published, never the private key.
- Any future pairing hand-over that identifies the app by package and certificate must allow both certificate sets.
- Two repository settings would protect these releases and are not part of this change: tag rules for `android-play-v*` and `companion`, and immutable releases.

## Reopen when

Google resets or rotates the upload key, or the direct APK needs a signing identity that is independent of Play.
