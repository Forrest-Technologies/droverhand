import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Isolated probes of cookie-boundary heuristics that do not use the Public
 * Suffix List. These probes are not OkHttp replacements. They exist to show
 * that TLD-only and last-two-labels rules accept Domain values that stock
 * OkHttp 4.9.2 rejects.
 */
public final class UnsafeAlternativeProbe {
    record Case(String id, String host, String domain, boolean stockAcceptsParent, String why) {
    }

    static final List<Case> CASES = List.of(
        new Case("U01", "www.example.com", "example.com", true, "registrable parent under .com"),
        new Case("U02", "www.example.com", "com", false, "TLD public suffix"),
        new Case("U03", "www.example.co.uk", "co.uk", false, "multi-label ICANN suffix"),
        new Case("U04", "www.example.co.uk", "example.co.uk", true, "registrable under co.uk"),
        new Case("U05", "www.foo.ck", "foo.ck", false, "*.ck wildcard suffix"),
        new Case("U06", "evil.github.io", "github.io", false, "private suffix github.io"),
        new Case("U07", "x.blogspot.com", "blogspot.com", false, "private suffix blogspot.com"),
        new Case("U08", "bucket.s3.amazonaws.com", "s3.amazonaws.com", false, "private suffix s3.amazonaws.com"),
        new Case("U09", "www.食狮.com.cn", "com.cn", false, "multi-label IDN ICANN suffix"),
        new Case("U10", "www.shishi.中国", "中国", false, "Unicode TLD"));

    static final List<String> FAILURES = new ArrayList<>();

    public static void main(String[] args) {
        var rows = new ArrayList<String>();
        rows.add("id\thost\tdomain\tstock-parent\ttld-only\tlast-two-labels\tprevailing-star\twhy");
        var tldUnsafe = 0;
        var lastTwoUnsafe = 0;
        var prevailingUnsafe = 0;
        for (var c : CASES) {
            var tld = tldOnlyAccepts(c.host(), c.domain());
            var lastTwo = lastTwoLabelsAccepts(c.host(), c.domain());
            var prevailing = prevailingStarAccepts(c.host(), c.domain());
            rows.add(String.join("\t", c.id(), c.host(), c.domain(),
                c.stockAcceptsParent() ? "accept" : "reject",
                tld ? "accept" : "reject",
                lastTwo ? "accept" : "reject",
                prevailing ? "accept" : "reject",
                c.why()));
            if (!c.stockAcceptsParent() && tld) {
                tldUnsafe++;
            }
            if (!c.stockAcceptsParent() && lastTwo) {
                lastTwoUnsafe++;
            }
            if (!c.stockAcceptsParent() && prevailing) {
                prevailingUnsafe++;
            }
            if (c.stockAcceptsParent() && !tld) {
                fail(c.id() + " TLD-only unexpectedly rejected a stock-accepted parent");
            }
        }
        check(tldUnsafe >= 4, "TLD-only must accept multiple stock-rejected public suffixes, got " + tldUnsafe);
        check(lastTwoUnsafe >= 3, "last-two-labels must accept multiple stock-rejected public suffixes, got " + lastTwoUnsafe);
        check(prevailingUnsafe >= 4, "prevailing '*' must accept multiple stock-rejected public suffixes, got " + prevailingUnsafe);
        check(tldOnlyAccepts("www.example.co.uk", "co.uk"), "TLD-only must accept Domain=co.uk");
        check(lastTwoLabelsAccepts("www.example.co.uk", "co.uk"), "last-two-labels must accept Domain=co.uk");
        check(tldOnlyAccepts("evil.github.io", "github.io"), "TLD-only must accept Domain=github.io");
        check(lastTwoLabelsAccepts("evil.github.io", "github.io"),
            "last-two-labels must accept Domain=github.io");
        rows.forEach(System.out::println);
        System.out.println("tld-only broadened rejects: " + tldUnsafe);
        System.out.println("last-two-labels broadened rejects: " + lastTwoUnsafe);
        System.out.println("prevailing-star broadened rejects: " + prevailingUnsafe);
        if (!FAILURES.isEmpty()) {
            System.out.println("FAILURES:");
            FAILURES.forEach(f -> System.out.println("  " + f));
            System.exit(1);
        }
        System.out.println("UNSAFE_ALTERNATIVES_OK");
    }

    /** Public suffix is only the last label. co.uk and github.io become registrable. */
    static boolean tldOnlyAccepts(String host, String domain) {
        if (!domainMatch(host, domain) || host.equals(domain)) {
            return host.equals(domain);
        }
        return domain.indexOf('.') >= 0;
    }

    /**
     * Registrable domain is the last two labels. A Domain of those two labels is
     * accepted even when the Public Suffix List treats them as a suffix.
     */
    static boolean lastTwoLabelsAccepts(String host, String domain) {
        if (!domainMatch(host, domain)) {
            return false;
        }
        if (host.equals(domain)) {
            return true;
        }
        var hostLabels = labels(host);
        if (hostLabels.length < 2) {
            return false;
        }
        var registrable = hostLabels[hostLabels.length - 2] + "." + hostLabels[hostLabels.length - 1];
        return domain.equals(registrable) || domain.endsWith("." + registrable);
    }

    /**
     * PSL prevailing rule '*' with no other rules: every unknown TLD is a public
     * suffix, so eTLD+1 is always the last two labels. Same cookie broadening as
     * last-two-labels for these cases, except a two-label host is treated as
     * registrable rather than as a suffix.
     */
    static boolean prevailingStarAccepts(String host, String domain) {
        return lastTwoLabelsAccepts(host, domain);
    }

    static boolean domainMatch(String urlHost, String domain) {
        var host = urlHost.toLowerCase(Locale.ROOT);
        var d = domain.toLowerCase(Locale.ROOT);
        if (host.equals(d)) {
            return true;
        }
        return host.endsWith(d) && host.charAt(host.length() - d.length() - 1) == '.' && !isIp(host);
    }

    static String[] labels(String host) {
        return host.toLowerCase(Locale.ROOT).split("\\.");
    }

    static boolean isIp(String host) {
        return host.chars().allMatch(ch -> ch == '.' || (ch >= '0' && ch <= '9'));
    }

    static void check(boolean condition, String message) {
        if (!condition) {
            fail(message);
        }
    }

    static void fail(String message) {
        FAILURES.add(message);
    }

    private UnsafeAlternativeProbe() {
    }
}
