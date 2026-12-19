# Isolated OkHttp public-suffix investigation

This directory records a technical investigation of the MPL-2.0 Public Suffix List that ships in `com.squareup.okhttp3:okhttp:4.9.2` for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It does not adopt a replacement, vendor Public Suffix data, change license policy, edit the Android host, or grant a waiver.

The shipping host still resolves OkHttp 4.9.2. `okhttp-4.9.2.jar` still contains `okhttp3/internal/publicsuffix/publicsuffixes.gz` and the matching NOTICE.

## What to run

```sh
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
client/android/experiments/publicsuffix/run.sh
```

The script uses the cached OkHttp 4.9.2 JAR when the hash matches [pins.json](pins.json). Otherwise it fetches the Maven Central artifact. It then:

1. Checks the JAR, `publicsuffixes.gz`, and NOTICE hashes.
2. Inspects React Native 0.88.2 cookie wiring and OkHttp public-suffix call sites.
3. Runs cookie-boundary cases against the stock JAR, including Domain equal to host, parent Domain, wildcards, exceptions, IDN, private suffixes, and `HttpUrl.topPrivateDomain`.
4. Repeats a parent-domain call with `CookieJar.NO_COOKIES`.
5. Strips `publicsuffixes.gz` and NOTICE and records the missing-resource failure.
6. Replaces `PublicSuffixDatabase` with the experiment stand-in that returns null for every domain, and records how that differs from stock.
7. Probes TLD-only, last-two-labels, and prevailing-`*` heuristics that do not use the Public Suffix List.

Scratch output stays out of the repository. Set `PUBLICSUFFIX_EXPERIMENT_KEEP_SCRATCH=1` to keep the temporary directory.

This is a JVM experiment. It is not a device run, a React Native `fetch` on Android, or an `android.webkit.CookieManager` test.

## Findings from the 2026-12-18 run

See [evidence/RESULTS.md](evidence/RESULTS.md). The null stand-in never accepted a cookie that stock OkHttp rejected. It rejected 14 stock-accepted parent-domain cookies and made every `topPrivateDomain()` result null. That is narrower cookie storage, not equivalent behavior. Stripping the list without a replacement throws, then hangs.
