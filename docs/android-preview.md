# DroverHand on Android

Download the APK from the [GitHub prereleases](https://github.com/Forrest-Technologies/droverhand/releases) and open it on Android 7 or later. Enter the HTTPS address of your DroverHand server and sign in with your existing account.

The app is named **DroverHand** on the home screen. An earlier app named **Drover Preview** (`com.forresttechnologies.drover.preview`) is retired: it had its own package, so installing DroverHand never replaced it, and it no longer updates. While it is still installed, DroverHand asks at each start to remove it and opens its system page, where you choose **Uninstall**.

The preview remembers the server. With native sessions available on your server, the app stays signed in when Android stops the process. Older servers require signing in again. To change servers, sign out and choose **Use another server** on the sign-in screen; the same choice is offered when the server does not answer. Signing in to a tool server opens your browser and brings you back to the connection in the app; on an older server, finish it in the browser. Share text, links, images, or documents to **DroverHand** from another app, choose the bot, then review the draft and send it. In a conversation’s file card, choose **Save** for Android’s file picker or **Share** for the Android Sharesheet.

## Updating on a phone

**Companion** checks GitHub when you open it. It looks for a newer Companion APK on the same channel. Choose **Download update**, open the downloaded APK in your browser or Downloads, then choose **Update** in Android. If Android asks, allow installs from that browser for the installation. You can revoke that permission afterwards. Keep the current app installed to preserve pairing. Use **Check for updates** to retry.

**DroverHand from Google Play** asks Play for an update when you return to the app. When Play offers an immediate update, you can accept the Play prompt to download, install and restart. If you decline, the app waits a day before offering that version again. A newer version can appear sooner. **Account → About → Check for updates on Google Play** opens the listing at any time. This does not change Play's automatic update settings or make a build available before Play offers it to your account.

To verify, install an older Companion APK and a Play build from Internal testing. With newer versions published, check that the Companion download names the companion package, that declining Play leaves the app usable and that accepting updates it without visiting the testing link. Verify the GitHub build of the main app has no Play action. Older builds without these checks need one last manual update.

## Notifications

Install and configure a [UnifiedPush distributor](https://unifiedpush.org/users/distributors/). In DroverHand, open **Account → Notifications**, then turn on notifications and allow the Android permission when asked. Choose **Send a test notification** to check delivery to this device.

Tap an alert to open the conversation. A finished bot reply has a **Reply** action in the Android notification shade on Android 12 or later, when the server supports it. A locked phone asks to be unlocked before the reply is sent. Approval requests open the conversation for review.

If alerts arrive late, open **If notifications arrive late → Open battery settings**. Android takes you to settings for the distributor, where you can check whether it is allowed to run in the background.

## Build and release

The Uno Android app uses the `net11.0-android` target in `Drover.Native.slnx`. It does not replace the retired Drover Preview app, which had another package, so enter your server address and sign in on first launch.

Install JDK 21, the Android workload, and the SDK packages pinned in the Android preview workflow. Build the APK with:

```bash
dotnet publish src/Drover.Native -f net11.0-android -c Release \
  -p:DroverNativeTargetFrameworks=net11.0-android -p:AndroidPackageFormats=apk
```

Merging a reviewed pull request into `develop` publishes a signed Android prerelease. Promoting `develop` into `main` publishes a signed stable Android release. There is no separate `preview` branch.

Each release lists what changed. Its notes count and list the pull requests merged since the previous release of the same channel, so a prerelease is compared with the last prerelease and a stable release with the last stable release. Every release is considered, not only the most recent page of releases. If GitHub cannot supply the change list, the APK still publishes with the install line and no misleading summary.

Each run uses its workflow run number as the Android version code. The display versions are `0.1.<run>-preview.<run>` on `develop` and `0.1.<run>` on `main`; tags start with `android-v`. Keep the existing workflow file so its run numbers continue increasing. Both channels use the same package ID (`com.forresttechnologies.drover.client`) and certificate, so a later build can update an earlier installation.

Builds run on GitHub-hosted runners. Pull requests build unsigned APKs and never enter the signing environment. Release builds do not restore pull request caches. Only protected branch pushes or legacy protected preview tags can enter the `android-preview` signing environment. Despite its historical name, this environment signs both Android channels. The signing job receives only the keystore, password, alias and expected certificate digest; it verifies the certificate and alignment before publishing the APK and SHA-256 checksum.

Legacy `v0.1.0-android-preview.1` style tags remain supported when their commit is on `develop` or `main`. Automatic Android tags do not match the desktop release workflow. Android releases use `--latest=false`, including stable APK releases, so the desktop updater's latest release remains separate.

See [maintainer settings](maintainers.md#branches-and-android-releases) for the branch and environment restrictions required before enabling releases.

## Google Play Internal testing

The Android release workflow also builds an app bundle for the DroverHand client. Once enabled, protected pushes to `develop` publish a beta build and protected pushes to `main` publish a stable build. Both go to **Internal testing** in Google Play. Testers on that track get the highest version code, regardless of branch. The workflow skips a version that is already on the track or older. The companion remains a GitHub APK.

### First release setup

1. Create the free DroverHand app for `com.forresttechnologies.drover.client` in Play Console. Configure Play App Signing and upload the first signed bundle through Internal testing. Use the `unsigned-android-aab` artifact from a successful Android release workflow and sign it with `scripts/sign-android-play-bundle.sh` and the Play upload keystore. Add the intended testers in Play Console. The upload key can be replaced independently of the app signing key. If Play signs with a different app signing key from the GitHub APK, switching install sources requires uninstalling the existing app first.
2. Enable the Google Play Android Developer API in Google Cloud. Create a dedicated service account and grant it testing release access scoped to this app in Play Console. Keep production release permissions off. In Google Cloud, configure [Workload Identity Federation for GitHub Actions](https://github.com/google-github-actions/auth#workload-identity-federation). Restrict the provider to GitHub owner ID `176184553`, repository ID `1453320200`, environment `android-play-internal`, workflow `.github/workflows/android-preview.yml`, the push event, and the `develop` and `main` refs. Allow that federated identity to impersonate the dedicated service account.
3. Create the GitHub environment `android-play-internal` with branch policies for only `develop` and `main`. Set its variables `ANDROID_PLAY_WIF_PROVIDER`, `ANDROID_PLAY_SERVICE_ACCOUNT`, and `ANDROID_PLAY_UPLOAD_CERT_SHA256`. Set the environment secrets `ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64` and `ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD`. The PKCS#12 upload key alias is `droverhand-play-upload`. Keep a copy of the keystore and its password in Keeper.
4. After the first upload and access setup, set the repository variable `ANDROID_PLAY_INTERNAL_ENABLED` to `true`. Verify the next protected push moves the intended version into Play Console's Internal testing track. Replaying an older run leaves the current release intact.
