import java.io.IOException;
import java.io.PrintWriter;
import java.net.IDN;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

import com.sun.net.httpserver.HttpServer;

import okhttp3.Cookie;
import okhttp3.CookieJar;
import okhttp3.HttpUrl;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

/**
 * Cookie-boundary experiment for OkHttp 4.9.2 public-suffix data (#1836).
 *
 * Modes, each run in a fresh JVM because OkHttp keeps the list in a process-wide singleton:
 *   stock       stock okhttp-4.9.2.jar. Proves every expected decision in CASES against the
 *               shipped publicsuffixes.gz, both through Cookie.parse and through a real call.
 *   stripped    okhttp-4.9.2.jar with publicsuffixes.gz and NOTICE removed, nothing else.
 *               Records what happens when the data is deleted without an equivalent.
 *   failclosed  okhttp-4.9.2.jar with the data removed and PublicSuffixDatabase replaced by
 *               replacement/okhttp3/internal/publicsuffix/PublicSuffixDatabase.java.
 *   nocookies   stock jar with CookieJar.NO_COOKIES. Parent-domain Set-Cookie must not load
 *               the list, matching DroverHand StreamingHttpClient and RN withCredentials=false.
 *
 * The end-to-end path uses a loopback JDK HttpServer and a Dns that maps every name to
 * 127.0.0.1, so OkHttp's BridgeInterceptor parses Set-Cookie exactly as it does for the
 * React Native networking client. Nothing leaves the machine.
 *
 * OkHttp 4.9.2 Cookie.parse consults PublicSuffixDatabase only when Domain is a proper
 * suffix of the request host. Domain equal to the host is accepted without that lookup.
 */
public final class CookieBoundaryTest {
    enum Kind { HOST_ONLY, SAME_HOST, PARENT, UNRELATED, IP }

    record Case(String id, String category, Kind kind, String url, String setCookie, boolean stockAccepts, String why) {
    }

    record TopCase(String url, String stockTopPrivateDomain) {
    }

    static final List<Case> CASES = List.of(
        new Case("B01", "boundary", Kind.HOST_ONLY, "https://www.example.com/", "sid=1", true, "host-only cookie"),
        new Case("B02", "boundary", Kind.SAME_HOST, "https://www.example.com/", "sid=1; Domain=www.example.com", true, "Domain equals host"),
        new Case("B03", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; Domain=example.com", true, "registrable parent"),
        new Case("B04", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; Domain=.example.com", true, "leading dot is ignored"),
        new Case("B05", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; domain=EXAMPLE.COM", true, "attribute name and value are case-insensitive"),
        new Case("B06", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; Domain=com", false, "TLD is a public suffix"),
        new Case("B07", "boundary", Kind.UNRELATED, "https://www.example.com/", "sid=1; Domain=example.org", false, "no domain match"),
        new Case("B08", "boundary", Kind.PARENT, "https://www.example.co.uk/", "sid=1; Domain=co.uk", false, "multi-label ICANN suffix"),
        new Case("B09", "boundary", Kind.PARENT, "https://www.example.co.uk/", "sid=1; Domain=example.co.uk", true, "registrable under co.uk"),
        new Case("B10", "boundary", Kind.PARENT, "https://a.b.example.com/", "sid=1; Domain=b.example.com", true, "deeper parent below registrable domain"),
        new Case("B11", "boundary", Kind.IP, "https://127.0.0.1/", "sid=1; Domain=0.0.1", false, "IP hosts never domain-match"),
        new Case("B12", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; Domain=example.com; Domain=com", false, "last Domain attribute wins"),
        new Case("B13", "boundary", Kind.SAME_HOST, "https://github.io/", "sid=1; Domain=github.io", true, "4.9.2 skips the suffix check when Domain equals host"),
        new Case("B14", "boundary", Kind.PARENT, "https://www.example.com/", "sid=1; Domain=example.com", true, "registrable parent used again for subdomain match"),
        new Case("W01", "wildcard", Kind.PARENT, "https://www.foo.ck/", "sid=1; Domain=foo.ck", false, "*.ck makes foo.ck a suffix"),
        new Case("W02", "wildcard", Kind.PARENT, "https://a.www.foo.ck/", "sid=1; Domain=www.foo.ck", true, "registrable below *.ck"),
        new Case("W03", "wildcard", Kind.PARENT, "https://www.foo.kawasaki.jp/", "sid=1; Domain=foo.kawasaki.jp", false, "*.kawasaki.jp"),
        new Case("W04", "wildcard", Kind.PARENT, "https://a.www.foo.kawasaki.jp/", "sid=1; Domain=www.foo.kawasaki.jp", true, "registrable below *.kawasaki.jp"),
        new Case("E01", "exception", Kind.PARENT, "https://a.www.ck/", "sid=1; Domain=www.ck", true, "!www.ck"),
        new Case("E02", "exception", Kind.PARENT, "https://a.city.kawasaki.jp/", "sid=1; Domain=city.kawasaki.jp", true, "!city.kawasaki.jp"),
        new Case("E03", "exception", Kind.PARENT, "https://www.ck/", "sid=1; Domain=ck", false, "exception does not open the TLD"),
        new Case("I01", "idn", Kind.PARENT, "https://www.食狮.com.cn/", "sid=1; Domain=食狮.com.cn", true, "Unicode registrable domain"),
        new Case("I02", "idn", Kind.PARENT, "https://www.食狮.公司.cn/", "sid=1; Domain=公司.cn", false, "Unicode public suffix"),
        new Case("I03", "idn", Kind.PARENT, "https://www.食狮.公司.cn/", "sid=1; Domain=xn--55qx5d.cn", false, "Punycode public suffix"),
        new Case("I04", "idn", Kind.PARENT, "https://www.shishi.中国/", "sid=1; Domain=中国", false, "Unicode TLD"),
        new Case("I05", "idn", Kind.PARENT, "https://www.shishi.中国/", "sid=1; Domain=shishi.中国", true, "registrable under Unicode TLD"),
        new Case("I06", "idn", Kind.SAME_HOST, "https://www.食狮.com.cn/", "sid=1; Domain=www.食狮.com.cn", true, "Unicode Domain equals host"),
        new Case("P01", "private", Kind.PARENT, "https://evil.github.io/", "sid=1; Domain=github.io", false, "private suffix github.io"),
        new Case("P02", "private", Kind.PARENT, "https://a.alice.github.io/", "sid=1; Domain=alice.github.io", true, "registrable under github.io"),
        new Case("P03", "private", Kind.PARENT, "https://x.blogspot.com/", "sid=1; Domain=blogspot.com", false, "private suffix blogspot.com"),
        new Case("P04", "private", Kind.PARENT, "https://bucket.s3.amazonaws.com/", "sid=1; Domain=s3.amazonaws.com", false, "private suffix s3.amazonaws.com"),
        new Case("P05", "private", Kind.PARENT, "https://a.bucket.s3.amazonaws.com/", "sid=1; Domain=bucket.s3.amazonaws.com", true, "registrable under s3.amazonaws.com"));

    static final List<TopCase> TOP_CASES = List.of(
        new TopCase("https://www.example.com/", "example.com"),
        new TopCase("https://www.example.co.uk/", "example.co.uk"),
        new TopCase("https://co.uk/", null),
        new TopCase("https://foo.ck/", null),
        new TopCase("https://a.www.foo.ck/", "www.foo.ck"),
        new TopCase("https://a.www.ck/", "www.ck"),
        new TopCase("https://github.io/", null),
        new TopCase("https://a.alice.github.io/", "alice.github.io"),
        new TopCase("https://www.食狮.com.cn/", "xn--85x722f.com.cn"),
        new TopCase("https://127.0.0.1/", null));

    static final String MISSING_MESSAGE = "Unable to load publicsuffixes.gz resource from the classpath.";

    private static final Map<String, List<Cookie>> SAVED = new ConcurrentHashMap<>();
    private static final List<String> FAILURES = new CopyOnWriteArrayList<>();

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            throw new IllegalArgumentException("usage: CookieBoundaryTest stock|stripped|failclosed|nocookies <out.tsv>");
        }
        var mode = args[0];
        var out = Path.of(args[1]);
        var resource = Class.forName("okhttp3.internal.publicsuffix.PublicSuffixDatabase").getResource("publicsuffixes.gz");
        System.out.println("mode " + mode + ", publicsuffixes.gz on classpath: " + (resource != null));

        var server = startServer();
        try {
            var client = "nocookies".equals(mode)
                ? noCookieClient(server.getAddress().getPort())
                : client(server.getAddress().getPort());
            switch (mode) {
                case "stock" -> runStock(resource != null, client, server.getAddress().getPort(), out);
                case "stripped" -> runStripped(resource != null, client, server.getAddress().getPort(), out);
                case "failclosed" -> runFailClosed(resource != null, client, server.getAddress().getPort(), out);
                case "nocookies" -> runNoCookies(resource != null, client, server.getAddress().getPort(), out);
                default -> throw new IllegalArgumentException("unknown mode " + mode);
            }
        } finally {
            server.stop(0);
        }

        if (!FAILURES.isEmpty()) {
            System.out.println("FAILURES:");
            FAILURES.forEach(f -> System.out.println("  " + f));
            System.exit(1);
        }
        System.out.println(mode.toUpperCase() + "_OK");
        // Stripped mode leaves daemon threads parked on OkHttp's latch; exit explicitly.
        System.exit(0);
    }

    static void runStock(boolean resourcePresent, OkHttpClient client, int port, Path out) throws Exception {
        check(resourcePresent, "stock jar must carry publicsuffixes.gz");
        var rows = new ArrayList<String>();
        for (var c : CASES) {
            var parsed = Cookie.parse(HttpUrl.get(c.url()), c.setCookie());
            var direct = parsed == null ? "reject" : "accept";
            var call = endToEnd(client, port, c);
            var expected = c.stockAccepts() ? "accept" : "reject";
            check(direct.equals(expected), c.id() + " Cookie.parse " + direct + ", expected " + expected + " (" + c.why() + ")");
            check(call.equals(expected), c.id() + " call " + call + ", expected " + expected + " (" + c.why() + ")");
            if (parsed != null) {
                if (c.kind() == Kind.HOST_ONLY) {
                    check(parsed.hostOnly(), c.id() + " host-only cookie must set hostOnly");
                }
                if (c.kind() == Kind.SAME_HOST || c.kind() == Kind.PARENT) {
                    check(!parsed.hostOnly(), c.id() + " Domain cookie must not be hostOnly");
                }
            }
            rows.add(row(c, direct, call));
        }
        var parent = Cookie.parse(HttpUrl.get("https://www.example.com/"), "sid=1; Domain=example.com");
        check(parent != null && parent.matches(HttpUrl.get("https://api.example.com/")),
            "stock Domain=example.com cookie must match api.example.com");
        check(parent != null && !parent.matches(HttpUrl.get("https://example.org/")),
            "stock Domain=example.com cookie must not match example.org");
        rows.add("match\tDomain=example.com\tapi.example.com\t" + (parent != null && parent.matches(HttpUrl.get("https://api.example.com/"))));
        for (var t : TOP_CASES) {
            var got = HttpUrl.get(t.url()).topPrivateDomain();
            check(java.util.Objects.equals(got, t.stockTopPrivateDomain()), "topPrivateDomain " + t.url() + " = " + got + ", expected " + t.stockTopPrivateDomain());
            rows.add("top\t" + t.url() + "\t" + got);
        }
        write(out, rows);
    }

    static void runStripped(boolean resourcePresent, OkHttpClient client, int port, Path out) throws Exception {
        check(!resourcePresent, "stripped jar must not carry publicsuffixes.gz");
        var rows = new ArrayList<String>();

        for (var c : CASES) {
            if (c.kind() == Kind.PARENT) {
                continue;
            }
            var direct = direct(c);
            var expected = c.stockAccepts() ? "accept" : "reject";
            check(direct.equals(expected), c.id() + " Cookie.parse " + direct + ", expected " + expected);
            rows.add(row(c, direct, "-"));
        }

        var first = CASES.stream().filter(c -> c.id().equals("B03")).findFirst().orElseThrow();
        var firstOutcome = direct(first);
        rows.add(row(first, firstOutcome, "-"));
        check(firstOutcome.equals("error:IllegalStateException:" + MISSING_MESSAGE), "first parent-domain parse should throw IllegalStateException, got " + firstOutcome);

        var second = CASES.stream().filter(c -> c.id().equals("B06")).findFirst().orElseThrow();
        var secondOutcome = inDaemon(() -> direct(second), 3);
        rows.add(row(second, secondOutcome, "-"));
        check(secondOutcome.equals("blocked"), "second parent-domain parse should block, got " + secondOutcome);

        var call = CASES.stream().filter(c -> c.id().equals("P01")).findFirst().orElseThrow();
        var callOutcome = inDaemon(() -> endToEnd(client, port, call), 3);
        rows.add(row(call, "-", callOutcome));
        check(callOutcome.equals("blocked"), "a call with a parent-domain Set-Cookie should block, got " + callOutcome);

        var topOutcome = inDaemon(() -> String.valueOf(HttpUrl.get("https://www.example.com/").topPrivateDomain()), 3);
        rows.add("top\thttps://www.example.com/\t" + topOutcome);
        check(topOutcome.equals("blocked"), "topPrivateDomain should block, got " + topOutcome);

        write(out, rows);
    }

    static void runFailClosed(boolean resourcePresent, OkHttpClient client, int port, Path out) throws Exception {
        check(!resourcePresent, "fail-closed jar must not carry publicsuffixes.gz");
        var psd = Class.forName("okhttp3.internal.publicsuffix.PublicSuffixDatabase");
        var fields = new ArrayList<String>();
        for (var f : psd.getDeclaredFields()) {
            fields.add(f.getName());
        }
        check(!fields.contains("listRead") && !fields.contains("readCompleteLatch"), "stock PublicSuffixDatabase is still on the classpath: " + fields);

        var rows = new ArrayList<String>();
        var narrowed = new ArrayList<String>();
        for (var c : CASES) {
            var parsed = Cookie.parse(HttpUrl.get(c.url()), c.setCookie());
            var direct = parsed == null ? "reject" : "accept";
            var call = endToEnd(client, port, c);
            rows.add(row(c, direct, call));
            check(direct.equals(call), c.id() + " Cookie.parse " + direct + " but call " + call);
            check(direct.equals("accept") || direct.equals("reject"), c.id() + " unexpected outcome " + direct);
            if (!c.stockAccepts()) {
                check(direct.equals("reject"), c.id() + " WEAKENED: stock rejects, fail-closed " + direct + " (" + c.why() + ")");
            }
            if (c.kind() == Kind.PARENT) {
                check(direct.equals("reject"), c.id() + " parent-domain cookie must be rejected, got " + direct);
            } else {
                var expected = c.stockAccepts() ? "accept" : "reject";
                check(direct.equals(expected), c.id() + " non-parent case changed: " + direct + ", stock " + expected);
            }
            if (c.stockAccepts() && direct.equals("reject")) {
                narrowed.add(c.id() + " " + c.why());
            }
            if (parsed != null && (c.kind() == Kind.SAME_HOST)) {
                check(!parsed.hostOnly(), c.id() + " 4.9.2 Domain=host cookie stays non-hostOnly under fail-closed");
            }
        }
        var parent = Cookie.parse(HttpUrl.get("https://www.example.com/"), "sid=1; Domain=example.com");
        check(parent == null, "fail-closed must reject Domain=example.com from www.example.com");
        rows.add("match\tDomain=example.com\tapi.example.com\tfalse");
        for (var t : TOP_CASES) {
            var got = HttpUrl.get(t.url()).topPrivateDomain();
            check(got == null, "topPrivateDomain " + t.url() + " should be null, got " + got);
            rows.add("top\t" + t.url() + "\t" + got);
        }

        var threads = 32;
        var done = new CountDownLatch(threads);
        var error = new AtomicReference<Throwable>();
        for (var i = 0; i < threads; i++) {
            var t = new Thread(() -> {
                try {
                    for (var round = 0; round < 50; round++) {
                        for (var c : CASES) {
                            Cookie.parse(HttpUrl.get(c.url()), c.setCookie());
                        }
                    }
                } catch (Throwable e) {
                    error.compareAndSet(null, e);
                } finally {
                    done.countDown();
                }
            });
            t.setDaemon(true);
            t.start();
        }
        check(done.await(20, TimeUnit.SECONDS), "concurrent parsing did not finish");
        check(error.get() == null, "concurrent parsing threw " + error.get());
        rows.add("concurrency\t" + threads + " threads x 50 rounds x " + CASES.size() + " cases\tfinished");

        System.out.println("narrowed (stock accepts, fail-closed rejects): " + narrowed.size());
        narrowed.forEach(n -> System.out.println("  " + n));
        check(narrowed.size() >= 10, "fail-closed must narrow stock-accepted parent cookies, got " + narrowed.size());
        write(out, rows);
    }

    static void runNoCookies(boolean resourcePresent, OkHttpClient client, int port, Path out) throws Exception {
        check(resourcePresent, "nocookies mode uses the stock jar");
        var rows = new ArrayList<String>();
        var parent = CASES.stream().filter(c -> c.id().equals("B03")).findFirst().orElseThrow();
        var call = endToEnd(client, port, parent);
        rows.add(row(parent, "-", call));
        check(call.equals("reject"), "NO_COOKIES must not store the parent-domain cookie, got " + call);
        var suffix = CASES.stream().filter(c -> c.id().equals("B06")).findFirst().orElseThrow();
        var suffixCall = endToEnd(client, port, suffix);
        rows.add(row(suffix, "-", suffixCall));
        check(suffixCall.equals("reject"), "NO_COOKIES must not store Domain=com, got " + suffixCall);
        write(out, rows);
    }

    static String direct(Case c) {
        try {
            var cookie = Cookie.parse(HttpUrl.get(c.url()), c.setCookie());
            return cookie == null ? "reject" : "accept";
        } catch (RuntimeException e) {
            return "error:" + e.getClass().getSimpleName() + ":" + e.getMessage();
        }
    }

    static String endToEnd(OkHttpClient client, int port, Case c) {
        var url = HttpUrl.get(c.url()).newBuilder().scheme("http").port(port).encodedPath("/case/" + c.id()).build();
        SAVED.remove(url.encodedPath());
        try (Response response = client.newCall(new Request.Builder().url(url).build()).execute()) {
            if (response.code() != 200) {
                return "error:http " + response.code();
            }
        } catch (IOException | RuntimeException e) {
            return "error:" + e.getClass().getSimpleName() + ":" + e.getMessage();
        }
        var saved = SAVED.getOrDefault(url.encodedPath(), List.of());
        return saved.isEmpty() ? "reject" : "accept";
    }

    interface Probe {
        String run() throws Exception;
    }

    static String inDaemon(Probe probe, int seconds) throws InterruptedException {
        var result = new AtomicReference<String>();
        var t = new Thread(() -> {
            try {
                result.set(probe.run());
            } catch (Throwable e) {
                result.set("error:" + e.getClass().getSimpleName() + ":" + e.getMessage());
            }
        });
        t.setDaemon(true);
        t.start();
        t.join(TimeUnit.SECONDS.toMillis(seconds));
        if (t.isAlive()) {
            return "blocked";
        }
        return result.get();
    }

    static HttpServer startServer() throws IOException {
        var byId = new LinkedHashMap<String, Case>();
        for (var c : CASES) {
            byId.put(c.id(), c);
        }
        var server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/case/", exchange -> {
            var id = exchange.getRequestURI().getPath().substring("/case/".length());
            var c = byId.get(id);
            if (c == null) {
                exchange.sendResponseHeaders(404, -1);
            } else {
                exchange.getResponseHeaders().add("Set-Cookie", asciiHeader(c.setCookie()));
                exchange.sendResponseHeaders(200, -1);
            }
            exchange.close();
        });
        server.setExecutor(java.util.concurrent.Executors.newCachedThreadPool(r -> {
            var t = new Thread(r);
            t.setDaemon(true);
            return t;
        }));
        server.start();
        return server;
    }

    static OkHttpClient client(int port) {
        var jar = new CookieJar() {
            @Override
            public void saveFromResponse(HttpUrl url, List<Cookie> cookies) {
                SAVED.put(url.encodedPath(), List.copyOf(cookies));
            }

            @Override
            public List<Cookie> loadForRequest(HttpUrl url) {
                return Collections.emptyList();
            }
        };
        return baseClient(jar);
    }

    static OkHttpClient noCookieClient(int port) {
        return baseClient(CookieJar.NO_COOKIES);
    }

    static OkHttpClient baseClient(CookieJar jar) {
        return new OkHttpClient.Builder()
            .proxy(Proxy.NO_PROXY)
            .dns(hostname -> List.of(InetAddress.getByAddress(hostname, new byte[] {127, 0, 0, 1})))
            .cookieJar(jar)
            .followRedirects(false)
            .retryOnConnectionFailure(false)
            .build();
    }

    /** HTTP headers on the wire are ASCII; send the Domain value of IDN cases as Punycode. */
    static String asciiHeader(String header) {
        if (StandardCharsets.US_ASCII.newEncoder().canEncode(header)) {
            return header;
        }
        var parts = header.split(";", -1);
        for (var i = 0; i < parts.length; i++) {
            var eq = parts[i].indexOf('=');
            if (eq > 0 && parts[i].substring(0, eq).trim().equalsIgnoreCase("domain")) {
                parts[i] = parts[i].substring(0, eq + 1) + IDN.toASCII(parts[i].substring(eq + 1).trim());
            }
        }
        return String.join(";", parts);
    }

    static String row(Case c, String direct, String call) {
        return String.join("\t", c.id(), c.category(), c.kind().name(), c.url(), c.setCookie(),
            c.stockAccepts() ? "accept" : "reject", direct, call);
    }

    static void write(Path out, List<String> rows) throws IOException {
        try (var w = new PrintWriter(Files.newBufferedWriter(out, StandardCharsets.UTF_8))) {
            w.println("id\tcategory\tkind\turl\tset-cookie\tstock-expected\tcookie-parse\tcall");
            rows.forEach(w::println);
        }
        rows.forEach(r -> System.out.println("  " + r));
    }

    static void check(boolean condition, String message) {
        if (!condition) {
            FAILURES.add(message);
        }
    }

    private CookieBoundaryTest() {
    }
}
