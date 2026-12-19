# OkHttp 4.9.2 public-suffix investigation results

Evidence date: 2026-12-18. Command: `client/android/experiments/publicsuffix/run.sh` with JDK 21. This record grants no adoption, replacement, allowlist change, policy exception, or legal clearance.

The earlier unverified drafts were recovered from local checkpoint `ac2c6b1dd7f52bf841e04541ef3d31e24bd857cb`. Those drafts already sketched a null-returning `PublicSuffixDatabase` and a cookie-boundary harness. This run inspected them against OkHttp 4.9.2 source and bytecode, then completed the missing cases.

## What ships

| Item | Value |
| --- | --- |
| Coordinate | `com.squareup.okhttp3:okhttp:4.9.2` |
| JAR SHA-256 | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| `publicsuffixes.gz` | 37,730 bytes, SHA-256 `a1ef3d0e4ec2cbce14c1884ab0f3a4fef46e258de83530dc562ebb805bdb12fd` |
| NOTICE SHA-256 | `8a9c58fbded5ea3474315e4a9824ca8b1486098a1a03e897e0b19419d5e1876a` |
| POM license | Apache-2.0 only |
| NOTICE | compiled from the Public Suffix List, MPL-2.0 |

The NOTICE matches [OkHttp tag `parent-4.9.2`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/resources/okhttp3/internal/publicsuffix/NOTICE). The Public Suffix List [`LICENSE`](https://github.com/publicsuffix/list/blob/master/LICENSE) is MPL-2.0. Source form is `public_suffix_list.dat`, not only OkHttp’s compiled gzip. Current [`licenses/allowed.json`](../../../../../licenses/allowed.json) excludes MPL-2.0. This experiment does not propose adding it.

OkHttp 4.9.2 classes that mention `PublicSuffixDatabase` are the database itself, `Cookie$Companion`, and `HttpUrl`. React Native 0.88.2 release classes do not mention `PublicSuffixDatabase` or `topPrivateDomain`.

## How OkHttp 4.9.2 uses the list

From [`Cookie.kt` at `parent-4.9.2`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/kotlin/okhttp3/Cookie.kt):

- A cookie with no `Domain` attribute is host-only. The list is not consulted.
- A `Domain` that does not domain-match the request host is rejected. The list is not consulted.
- A `Domain` equal to the request host is accepted without a public-suffix lookup. The stock run accepted `Domain=github.io` on host `github.io`.
- A `Domain` that is a proper suffix of the host is rejected when `getEffectiveTldPlusOne(domain)` returns null.

[`HttpUrl.topPrivateDomain`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/kotlin/okhttp3/HttpUrl.kt) returns `getEffectiveTldPlusOne(host)` for a non-IP host.

[`HttpHeaders.receiveHeaders`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/kotlin/okhttp3/internal/http/HttpHeaders.kt) returns immediately when the jar is `CookieJar.NO_COOKIES`, so that path does not parse `Set-Cookie` and does not load the list. DroverHand `StreamingHttpClient` uses `NO_COOKIES`. React Native 0.88.2 [`NetworkingModule`](https://github.com/facebook/react-native/blob/v0.88.2/packages/react-native/ReactAndroid/src/main/java/com/facebook/react/modules/network/NetworkingModule.kt) sets `NO_COOKIES` when `withCredentials` is false. When credentials are enabled, it installs `JavaNetCookieJar(ForwardingCookieHandler)`, and `ForwardingCookieHandler` stores cookies in `android.webkit.CookieManager`. OkHttp still parses `Set-Cookie` before that jar runs.

If `publicsuffixes.gz` is missing, [`PublicSuffixDatabase.readTheList`](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/kotlin/okhttp3/internal/publicsuffix/PublicSuffixDatabase.kt) returns without counting down `readCompleteLatch`. The first lookup throws `IllegalStateException: Unable to load publicsuffixes.gz resource from the classpath.` Later lookups wait on the latch.

## Cookie-boundary results

`run.sh` completed with `EXPERIMENT_OK`. Each stock case was checked through `Cookie.parse` and through a loopback call whose DNS mapped every name to `127.0.0.1`.

| Case | Request host | `Domain` | Stock 4.9.2 |
| --- | --- | --- | --- |
| Host-only | `www.example.com` | absent | accept, `hostOnly` |
| Domain equals host | `www.example.com` | `www.example.com` | accept, not host-only |
| Domain equals host, followed by subdomain match | `www.example.com` then `api.example.com` | `example.com` | accept, and the stored cookie matches `api.example.com` |
| Registrable parent | `www.example.com` | `example.com` | accept |
| Leading dot and case | `www.example.com` | `.example.com`, `EXAMPLE.COM` | accept |
| TLD | `www.example.com` | `com` | reject |
| Unrelated | `www.example.com` | `example.org` | reject |
| Multi-label ICANN | `www.example.co.uk` | `co.uk` | reject |
| Registrable under `co.uk` | `www.example.co.uk` | `example.co.uk` | accept |
| Wildcard `*.ck` | `www.foo.ck` | `foo.ck` | reject |
| Below wildcard | `a.www.foo.ck` | `www.foo.ck` | accept |
| Exception `!www.ck` | `a.www.ck` | `www.ck` | accept |
| Exception does not open the TLD | `www.ck` | `ck` | reject |
| IDN registrable | `www.食狮.com.cn` | `食狮.com.cn` | accept |
| IDN suffix, Unicode and Punycode | `www.食狮.公司.cn` | `公司.cn`, `xn--55qx5d.cn` | reject |
| Unicode TLD | `www.shishi.中国` | `中国` | reject |
| Private `github.io` | `evil.github.io` | `github.io` | reject |
| Domain equals private suffix host | `github.io` | `github.io` | accept on 4.9.2, because Domain equals host |
| Registrable under `github.io` | `a.alice.github.io` | `alice.github.io` | accept |
| Private `blogspot.com`, `s3.amazonaws.com` | matching children | those suffixes | reject |
| IP host | `127.0.0.1` | `0.0.1` | reject |

`topPrivateDomain` matched the stock list: `example.com`, `example.co.uk`, null for `co.uk` and `github.io`, `www.ck` for the exception host, `xn--85x722f.com.cn` for the IDN host, and null for the IP.

`CookieJar.NO_COOKIES` completed parent-domain `Set-Cookie` calls without storing a cookie.

## Recovered draft: null for every domain

The recovered stand-in makes `getEffectiveTldPlusOne` return null for every domain. The fail-closed run confirmed:

- Host-only cookies and Domain-equals-host cookies still follow 4.9.2 and do not need the list.
- Every stock-accepted parent-domain cookie in the table was rejected. Fourteen cases narrowed. None of the stock rejects became accepts.
- A `Domain=example.com` cookie from `www.example.com` was not stored, so it could not match `api.example.com`.
- Every `topPrivateDomain()` result was null, including `www.example.com`.
- 32 threads parsing every case for 50 rounds finished. The hang from a missing list did not occur.

The draft comment that Domain equal to host never reaches `PublicSuffixDatabase` is true for OkHttp 4.9.2. Later OkHttp master sources check the suffix even when Domain equals host and then downgrade a public-suffix host to host-only. That later behavior was not assumed here.

Returning null is fail-closed for parent-domain cookies. It is not equivalent to the Public Suffix List, and it is not a silent packaging change. React Native or any other caller that stores parent-domain cookies would stop sharing those cookies across subdomains. Callers of `topPrivateDomain()` would see null.

## Unsafe alternatives rejected

These options do not clear the MPL blocker, or they weaken cookie boundaries:

| Option | Result |
| --- | --- |
| Strip `publicsuffixes.gz` and leave stock `PublicSuffixDatabase` | First parent-domain parse throws. The next parse, a matching call, and `topPrivateDomain` block. Rejected. |
| TLD-only public suffix | Accepted `Domain=co.uk`, `foo.ck`, `github.io`, `blogspot.com`, `s3.amazonaws.com`, and `com.cn`, all of which stock rejects. Rejected. |
| Last-two-labels registrable domain | Same six stock-rejected suffixes accepted. Rejected. |
| PSL prevailing rule `*` with no list | Same broadening as last-two-labels for these cases. Rejected. |
| Keep the compiled list and relabel it | The gzip is compiled from the MPL Public Suffix List. Relabeling derived data is out of scope and does not change the shipped terms. |
| Guava `InternetDomainName` | Guava is Apache-2.0, and `PublicSuffixPatterns` is generated from the Public Suffix List. Shipping that data is still PSL-derived. Guava’s Apache header is not an independent dataset. |
| Apache HttpClient `PublicSuffixMatcher` | HttpClient downloads `effective_tld_names.dat` from publicsuffix.org and records MPL-2.0. Same data, extra library. |
| Upgrade OkHttp to 4.12.0 or 5.5.1 | Later OkHttp still ships Public Suffix data under MPL-2.0. React Native 0.88.2 pins 4.9.2. |
| Android `CookieManager` as the OkHttp database | CookieManager has no public-suffix lookup API. React Native already uses it after OkHttp parses cookies. It does not remove `publicsuffixes.gz` from the APK. This experiment did not run CookieManager on a device. |
| IANA delegated TLD list as a cookie boundary | The list names TLDs such as `uk` and `com`. It does not name `co.uk` or `github.io`. Using it as a public-suffix list is the TLD-only rule above. The IANA protocol-registry CC0 statement is not a recorded license for a cookie dataset in this repository, and CC0 is not on the allowlist. |
| Drop DroverHand’s direct OkHttp call | React Native, Fresco `imagepipeline-okhttp3`, and the unsigned APK still carry OkHttp 4.9.2 and the gzip. |

No independent public-suffix dataset under an allowlist license was pinned or verified here.

## Android compatibility and DroverHand uses

- Host `minSdk` is 24. The experiment ran on the JVM with the stock 4.9.2 JAR, not on a device or emulator.
- DroverHand session traffic on Android uses `credentials: 'omit'` and an origin-scoped JavaScript cookie jar. `StreamingHttpClient` uses `CookieJar.NO_COOKIES` and does not parse `Set-Cookie`.
- React Native networking still uses OkHttp. Image, WebSocket, and any `fetch` with credentials can still parse cookies through the public-suffix database.
- `publicsuffixes.gz` remains in the JAR and the APK even when a particular client disables cookies.

## Maintainer choices

1. Keep Android distribution blocked while the APK contains the MPL-covered list.
2. Ask Square or React Native for an artifact that no longer ships MPL-covered data, then re-audit the JAR, the APK, and cookie behavior.
3. Treat a fail-closed stand-in as a behavior change that needs its own product decision. It is not equivalent to stock cookie or `topPrivateDomain` behavior, and this experiment does not adopt it.
4. Do not strip the resource and leave stock OkHttp in place.
5. Do not replace the list with TLD-only, last-two-labels, Guava, HttpClient, or a relabeled copy of the Public Suffix List.
6. A policy edit that admitted MPL-2.0 would be a separate decision. This investigation does not propose that edit, a waiver, or legal clearance.

## What this experiment did not do

- No production Gradle, audit, notice, or allowlist edit.
- No device, emulator, signing, push, or pull request.
- No Android `CookieManager` runtime check.
- No proof that a future independent dataset matches the Public Suffix List.
- No legal opinion. License names above are inventory labels.
