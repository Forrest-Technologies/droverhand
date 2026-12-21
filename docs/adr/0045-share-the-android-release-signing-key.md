# 0045. The main app and companion share the Android release signing key

- Status: Accepted
- Supersedes the signing-key choice in [0044](0044-an-android-companion-offers-the-phones-screen.md)
- Tracking: #1604

## Context

The Android build produces a separate companion APK. The protected release workflow already holds a signing key for DroverHand. Android permits packages with different IDs to share a signing certificate and install side by side.

## Decision

Use the existing Android release signing key for both APKs. Keep the companion's package ID, `ai.droverhand.client.companion`, and publish it only on GitHub. The protected job verifies alignment and the expected certificate for each APK. Upload the signed companion APK and its SHA-256 as a protected workflow artifact, and update the fixed `companion` prerelease with the signed APK and the Chromium browser companion ZIP. The release is `--prerelease --latest=false`, so no Android release becomes GitHub's latest release.

## Consequences

The maintainer keeps one key. Compromise of that key affects both packages. Keep the signing key stable for future companion updates. Any future pairing hand-over must check the expected package and signing certificate together to identify the other app. The companion's pairing and accessibility approval stay unchanged.
