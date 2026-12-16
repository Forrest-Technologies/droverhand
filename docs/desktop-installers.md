# Desktop installers

Each version release includes desktop packages and SHA-256 checksum files. The package filename says `signed`, `signed-notarized`, or `unsigned`. Check that label before installation.

## Windows

Download the x64 MSIX. Open the file and choose **Install**. Windows verifies a signed package before installation. An unsigned dry-run package is for pipeline review and requires local developer installation settings.

## macOS

Download the DMG for the architecture named in its filename. Open it and drag DroverHand onto the Applications shortcut in the window, then open DroverHand from Applications. A production package is signed, notarized, and stapled. An unsigned package carries only an ad-hoc signature, so the first open is refused. Go to System Settings, Privacy & Security, and choose Open Anyway, or run `xattr -cr /Applications/DroverHand.app` once.

## Linux

Download the x64 `.deb` for Debian or Ubuntu, or use the x64 `.AppImage` for a portable install. Download the matching checksum. The attestation is the trust anchor. An armored signature in the same directory is optional and does not identify the publisher, because no public key fingerprint is published yet.

```bash
sha256sum --check drover-linux-x64-1.2.3-signed.deb.sha256
sudo apt install ./drover-linux-x64-1.2.3-signed.deb
```

For AppImage, run `chmod +x ./drover-linux-x64-1.2.3-unsigned.AppImage` and open the file. If FUSE is unavailable, run the file with `--appimage-extract-and-run`. The desktop update feed offers the `.deb`.

The installed `.deb` is available as `drover` and in the desktop application menu. An unsigned package is clearly named and can still be inspected and installed.

## Preview builds

A protected [Apple preview tag](ios-release.md#send-a-develop-build-to-testflight) publishes a signed and notarized Apple silicon DMG with a SHA-256 checksum and a GitHub attestation. For `v1.2.3-ios-preview.4`, download `drover-macos-arm64-1.2.3-preview.4-signed-notarized.dmg` from the matching prerelease. Use the original tag in the attestation command below.

Every merge to `develop` attaches unsigned desktop builds to the Android preview release, next to the signed APK. Each file has a matching `.sha256`.

* `drover-windows-x64-<version>-unsigned.exe`
* `drover-windows-arm64-<version>-unsigned.exe`
* `drover-macos-arm64-<version>-unsigned.dmg`
* `drover-linux-x64-<version>-unsigned.AppImage`

A macOS x64 (Intel) DMG is not built. Only Apple silicon is covered.

These files are unsigned and not notarized. macOS blocks the DMG's normal install, and Windows SmartScreen warns before it runs the exe. They carry no GitHub attestation either, so the checksum only proves the download matches the release asset. Verify it before you run anything.

```bash
sha256sum --check drover-linux-x64-0.1.2087-preview.2087-unsigned.AppImage.sha256
```

On macOS use `shasum -a 256 --check` with the same file. The desktop builds are uploaded after the APK release exists. If one fails, the APK release is unaffected, the other packages are still attached, and the workflow run is marked failed so the missing file is visible. That release then lacks the file for good, and the next merge publishes a new release.

## Verify provenance

Each package has a GitHub artifact attestation from the release workflow on the version tag. Verify the repository, the signer workflow, and the tag.

```bash
gh attestation verify drover-windows-x64-1.2.3-signed.msix \
  --repo Forrest-Technologies/droverhand \
  --signer-workflow Forrest-Technologies/droverhand/.github/workflows/release.yml \
  --source-ref refs/tags/v1.2.3
```

## The connector program

A release also carries `drover-connector`, the program that lets bots use a computer you allow (see [the local connector](architecture/23-local-connector.md)): `drover-connector-v1.2.3-linux-x64.tar.gz`, `drover-connector-v1.2.3-osx-arm64.tar.gz`, and `drover-connector-v1.2.3-win-x64.exe`, each with a `.sha256`. It is self-contained (no .NET to install) and unsigned, so macOS and Windows warn before the first start. Verify it the same way:

```bash
sha256sum --check drover-connector-v1.2.3-linux-x64.tar.gz.sha256
gh attestation verify drover-connector-v1.2.3-linux-x64.tar.gz \
  --repo Forrest-Technologies/droverhand \
  --signer-workflow Forrest-Technologies/droverhand/.github/workflows/release.yml \
  --source-ref refs/tags/v1.2.3
```

## Maintainer release setup

The `release` workflow builds on GitHub-hosted runners. Run **Actions → release → Run workflow** on a branch to build the Windows MSIX, macOS DMG, Linux DEB and AppImage, Android APK, and iOS Simulator app for testing. The workflow attests the unsigned desktop packages. It cannot publish a GitHub release. Version tags at commits on `main` may publish releases after the signing jobs pass through the protected `release` environment. A protected `vX.Y.Z-ios-preview.N` tag on `develop` runs [TestFlight](ios-release.md) and the Mac prerelease jobs independently.

Add these environment secrets when signing material exists.

* `WINDOWS_CERTIFICATE_BASE64`
* `WINDOWS_CERTIFICATE_PASSWORD`
* `MACOS_CERTIFICATE_BASE64`
* `MACOS_CERTIFICATE_PASSWORD`
* `APPLE_NOTARY_KEY_BASE64`
* `APPLE_NOTARY_KEY_ID`
* `APPLE_NOTARY_ISSUER_ID`
* `LINUX_GPG_PRIVATE_KEY_BASE64`
* `LINUX_GPG_PASSPHRASE`
* `UPDATE_SIGNING_PRIVATE_KEY`

Add the matching Ed25519 public value as the repository variable `UPDATE_SIGNING_PUBLIC_KEY`. It is public by
design and is embedded in packaged desktop builds. The private update key stays in the protected environment and
signs the automatic update feed. See [desktop update verification](desktop-updates.md).

The Windows certificate subject must be `CN=Forrest Technologies`, which matches the MSIX identity.

### macOS signing

The Apple Developer account holder manages the signing identity and the dedicated App Store Connect team key. Keep the original files and export password in the maintainer vault. Set these five secrets in both `release` and `apple-preview`. Keep the [iOS credentials](ios-release.md) separate.

1. In Keychain Access, use Certificate Assistant to request a certificate from a certificate authority and save the request to disk. In Apple Developer, create a Developer ID Application certificate with that request. Install the certificate on the same Mac and export the identity with its private key as a password-protected `.p12`. Set `MACOS_CERTIFICATE_BASE64` to the base64 file and `MACOS_CERTIFICATE_PASSWORD` to its export password. The current certificate expires on 15 January 2028.
2. In App Store Connect, open Users and Access → Integrations and create a dedicated team API key for notarization with Developer access. Download the `.p8` once. Set `APPLE_NOTARY_KEY_BASE64` to the base64 file, `APPLE_NOTARY_KEY_ID` to the key ID and `APPLE_NOTARY_ISSUER_ID` to the team issuer ID.
3. Encode either file with `base64 -i /path/to/file | tr -d '\n' | pbcopy`. Replace the certificate before expiry. The API key remains active until revoked. For routine rotation, create replacements, update both environments between releases, verify a fresh Apple preview and retire the old credentials.

The app uses the hardened runtime. `com.apple.security.cs.allow-jit` lets .NET compile managed code at runtime. `com.apple.security.device.audio-input` permits microphone input for recorded messages and calls. The build launches the ad-hoc signed app from the mounted image to check the bundled runtime. The signing job signs native dependencies, the app and the DMG with secure timestamps. It requires Apple to accept the DMG, staples and validates the ticket, then checks Gatekeeper and the mounted app signature before computing the checksum and attesting the DMG.

Apple previews require all five secrets. A missing set fails the Mac job. After publication, download through a browser on a Mac without a development build, drag the app to Applications and open it. Expect only the normal first-open confirmation. Sign in to a server, quit, reopen and confirm the account is still signed in. Record the macOS version and result in the pull request.

### Full release protection

The `release` environment allows deployment only from version tags, and a required reviewer must approve access. Pull request jobs and manual dry runs do not enter it. If a platform's complete secret set is missing on a protected tag, that platform publishes an artifact whose filename says `unsigned`. A partial secret set fails the job.

Recorded from `GET /repos/Forrest-Technologies/droverhand/environments/release` and its deployment branch policies on 2026-11-19. The required reviewer is unchanged. `can_admins_bypass` remains true.

```json
{
  "deployment_branch_policy": {
    "protected_branches": false,
    "custom_branch_policies": true
  },
  "branch_policies": [
    {
      "name": "v*",
      "type": "tag"
    }
  ]
}
```

GitHub registers manual dispatch from the workflow on the default branch. Before this workflow is present there, the first branch dry run may not appear in the workflow picker. After registration, choose the intended branch and enter a numeric three-part version. Never create a public test tag.
