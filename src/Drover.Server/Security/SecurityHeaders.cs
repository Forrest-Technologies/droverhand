namespace Drover.Server.Security;

/// <summary>
/// The headers every response carries. The content security policy allows no inline script and no remote origin;
/// <c>wasm-unsafe-eval</c> is there because the browser client's runtime is WebAssembly and requires it. Inline
/// styles and embedded fonts are allowed because browser extensions draw their own interface inside the page with
/// them, and a policy that forbids them leaves that interface spilled over Drover's as unstyled text. Drover itself
/// uses neither.
/// </summary>
public static class SecurityHeaders
{
    #region Private Fields

    // 180 days, no subdomains: the setting covers this name only.
    private const string StrictTransportSecurity = "max-age=15552000";

    private const string ContentSecurityPolicy =
        "default-src 'self'; "
        + "script-src 'self' 'wasm-unsafe-eval'; "
        + "worker-src 'self' blob:; "
        + "style-src 'self' 'unsafe-inline'; "
        + "img-src 'self' data:; "
        + "font-src 'self' data:; "
        + "connect-src 'self'; "
        + "object-src 'none'; "
        + "base-uri 'self'; "
        + "form-action 'self'; "
        + "frame-ancestors 'none'";

    #endregion

    #region Public Methods

    public static IApplicationBuilder UseSecurityHeaders(this IApplicationBuilder app)
    {
        var preview = app.ApplicationServices.GetService<PreviewOrigin>();
        var frameSource = preview is null ? "'none'" : preview.Preview.GetLeftPart(UriPartial.Authority);
        var policy = $"{ContentSecurityPolicy}; frame-src {frameSource}";

        return app.Use(async (context, next) =>
        {
            if (await PreviewFileEndpoints.TryServe(context))
            {
                return;
            }

            var malformedApiPath = HasEmptyApiSegment(context.Request.Path);
            context.Response.OnStarting(() =>
            {
                var headers = context.Response.Headers;

                // A stored file sets a stricter policy of its own, which sandboxes it and lets it load nothing.
                if (!headers.ContainsKey("Content-Security-Policy"))
                {
                    headers["Content-Security-Policy"] = policy;
                }

                headers["X-Content-Type-Options"] = "nosniff";
                headers["Referrer-Policy"] = "no-referrer";
                headers["X-Frame-Options"] = "DENY";

                // API answers are about one person and change with every action: no cache keeps them. A response
                // that chose its own policy, such as the event stream, keeps it.
                if (malformedApiPath || context.Request.Path.StartsWithSegments("/api"))
                {
                    if (!headers.ContainsKey("Cache-Control"))
                    {
                        headers.CacheControl = "no-store";
                    }
                }
                else if (!context.Request.Path.StartsWithSegments("/health")
                    && !headers.ContainsKey("Cache-Control"))
                {
                    headers.CacheControl = ClientFileCaching.AskEveryTime;
                }

                // Only over HTTPS: behind a trusted proxy the scheme is the one the person used. Plain HTTP on this
                // machine never gets it, so http://localhost is not pinned to HTTPS.
                if (context.Request.IsHttps)
                {
                    headers["Strict-Transport-Security"] = StrictTransportSecurity;
                }

                return Task.CompletedTask;
            });

            if (malformedApiPath)
            {
                context.Response.StatusCode = StatusCodes.Status404NotFound;
                return;
            }

            await next();
        });
    }

    #endregion

    #region Private Methods

    private static bool HasEmptyApiSegment(PathString path)
    {
        if (path.Value is not { } value || !value.Contains("//", StringComparison.Ordinal))
        {
            return false;
        }

        var segments = value.AsSpan().TrimStart('/');
        return segments.Equals("api", StringComparison.OrdinalIgnoreCase)
            || segments.StartsWith("api/", StringComparison.OrdinalIgnoreCase);
    }

    #endregion
}
