/*
 * Experiment-only stand-in for okhttp3.internal.publicsuffix.PublicSuffixDatabase
 * from OkHttp 4.9.2 (Apache-2.0). Written for DroverHand issue #1836. It is not
 * copied from OkHttp and contains no Public Suffix List data.
 *
 * This class is not equivalent to the stock database. getEffectiveTldPlusOne
 * always returns null, so every name is treated as a public suffix.
 *
 * OkHttp 4.9.2 Cookie.parse consults this method only when the Domain attribute
 * is a proper suffix of the request host. Returning null then rejects that
 * cookie. Domain equal to the host does not consult this class in 4.9.2.
 * HttpUrl.topPrivateDomain returns this method's result for a non-IP host, so
 * every such call becomes null.
 *
 * The cookie result is never broader than the stock Public Suffix List
 * decision. It is narrower for every registrable parent domain. That narrowing
 * is the point of the experiment: no list, no load, no latch, no hang. It is
 * not a safe drop-in replacement.
 *
 * Binary surface kept for the 4.9.2 call sites: Companion, Companion.get(),
 * and getEffectiveTldPlusOne(String). Stock members such as setListBytes and
 * PUBLIC_SUFFIX_RESOURCE are absent.
 */
package okhttp3.internal.publicsuffix;

public final class PublicSuffixDatabase {
    public static final Companion Companion = new Companion();

    private static final PublicSuffixDatabase INSTANCE = new PublicSuffixDatabase();

    public PublicSuffixDatabase() {
    }

    /** Always null: no domain is treated as registrable. */
    public final String getEffectiveTldPlusOne(String domain) {
        if (domain == null) {
            throw new NullPointerException("domain");
        }
        return null;
    }

    public static final class Companion {
        private Companion() {
        }

        public final PublicSuffixDatabase get() {
            return INSTANCE;
        }
    }
}
