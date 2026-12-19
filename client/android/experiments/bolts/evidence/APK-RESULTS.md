# Bolts 1.5.0 disposable debug APK results

Evidence date: 2026-12-18. Commands: `client/android/experiments/bolts/run-apk.sh`, then a local emulator install of the disposable debug APK. This record grants no adoption, publication, allowlist change, or release clearance.

## Build outputs

| Item | Value |
| --- | --- |
| Scratch `bolts-tasks` 1.5.0 JAR SHA-256 | `c6d7b2d21e047a00c8161f42ea8f61ccbd34834cdfc74366dbcf6a8ebfbc1c6e` |
| Scratch JAR bytes | 34,787 |
| Maven `bolts-tasks` 1.4.0 JAR SHA-256 | `9bc51e3eca853a9df2fbac62c2317db2c9ea619b95b5531c30440243daaccee2` |
| Probe JPEG SHA-256 | `59ed3e3e30de3c2a1be6bcebcff471f15fce3ad215b8cc7651c879d408f0bb04` |
| Probe JPEG bytes | 13,073 |
| Device-tested debug APK SHA-256 | `f1845f221e50eebf8fa364b59d60e15102788a37ef82273aa9311b8913574df2` |
| Later `run-apk.sh` rebuild APK SHA-256 | `d1abb8dd6b0d1f31ff13343e1b8be5882e443039f7e349abe355f7046a2e772f` |
| Debug APK bytes | 125,335,650 |
| Scratch application id | `com.forresttechnologies.drover.bolts.experiment` |

The scratch JAR hash matches the earlier JVM experiment. Debug APK hashes identify local builds only; a later `run-apk.sh` rebuild kept the same byte size and the same `bolts.Task` fingerprint, with a different APK hash.

## Classpath and APK

The disposable copy of the Android host first resolved `debugRuntimeClasspath` with stock `bolts-tasks-1.4.0.jar`. After the scratch init script excluded `com.parse.bolts:bolts-tasks` and added the scratch JAR, 1.4.0 was gone and `bolts-tasks-1.5.0-scratch.jar` was present.

`inspect_apk.py` extracted the debug APK dex files and compared the `bolts.Task` method instruction sizes with `d8 --min-api 24` output from both JARs:

- APK `bolts.Task` matched the scratch 1.5.0 JAR.
- APK `bolts.Task` did not match Maven 1.4.0.
- The APK contained `libnative-imagetranscoder.so` for the four packaged ABIs and the scratch probe JPEG asset.

The shipping `client/android` Gradle files were not edited.

## Emulator image load, disk cache, and transcode

Device: `DroverHand_Fold_API_36` (`emulator-5554`), Android 16. The existing `com.forresttechnologies.drover.client.dev` install was left in place. The experiment used a separate application id.

1. **React Native sample image.** The debug host launched the labeled sample sign-in screen. The shared `Face` `Image` rendered the bundled artwork. See [sample-signin-face.png](sample-signin-face.png).
2. **React Native JPEG load.** The scratch probe activity loaded `http://10.0.2.2:18765/probe.jpg` through React Native `Image`. Status became `loaded` at `640x640`. First `Image.queryCache` was `miss`. After `Image.prefetch`, the cache reported `disk`, then `memory` after decode.
3. **Disk cache across cold restart.** Fresco wrote `cache/image_cache/v2.ols100.1/13.0/v3EJoUceCFZ5VpkTcI8CpOUXju8.cnt` at 13,073 bytes. The process was killed, the HTTP server was stopped, and the probe activity was launched again. Logs reported `BOLTS_PROBE cache disk` and `BOLTS_PROBE loaded 640 640`. The cache file timestamp and size were unchanged. See [probe-cold-restart.png](probe-cold-restart.png).
4. **JPEG transcode.** `BoltsProbeActivity` ran Fresco `NativeJpegTranscoder.transcodeJpeg` on the packaged 640×640 probe JPEG with rotation 90, scale numerator 4, and quality 70. The report was `ok=true`, `before=640x640`, `after=320x320`, `bytes=7700`, `jpeg=true`.

## Limitations

1. This is a disposable debug APK, not a release candidate and not a published Bolts artifact.
2. The scratch overlays change the application id, add a probe activity, and allow cleartext only to `10.0.2.2`. Those overlays are not shipping host changes.
3. The sample sign-in image is a bundled data-URI artwork load. The disk-cache proof used the scratch probe’s network JPEG, because the sample fixture does not fetch a remote image.
4. `Image.queryCache` reports `memory` after decode. The cold-restart proof is the `disk` hit after process death with the HTTP server stopped.
5. JPEG transcode used Fresco’s native transcoder on device. React Native `Image` itself was not asked to rewrite the JPEG.
6. The 1.5.0 tag remains unsigned, unpublished on Maven Central, and archived upstream.
7. No release APK, Play bundle, signing credential, license-policy change, or audit-fixture change was made.

## Next steps

1. Keep the current host blocked on Bolts 1.4.0 until maintainers choose a path.
2. Prefer an upstream Fresco or React Native change that depends on a published MIT Bolts artifact.
3. A DroverHand-built artifact still needs a separate supply-chain review, a forced coordinate, and a release re-audit.
4. Re-run this experiment if the 1.5.0 tag, Fresco, React Native, or the scratch build inputs change.
