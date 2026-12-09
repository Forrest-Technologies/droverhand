namespace Drover.Domain.Sandboxes;

/// <summary>
/// Hosts every sandbox with named hosts may reach besides its own list: package registries, code hosts, language and
/// operating system downloads, and model provider APIs. A bot that builds software needs these on every task, and each
/// one serves code or data that is published for anyone to fetch. A name starting <c>*.</c> matches the names under it.
/// </summary>
public static class TrustedHosts
{
    #region Properties

    public static IReadOnlyList<string> All { get; } =
    [
        // Code hosts.
        "github.com", "*.github.com", "*.githubusercontent.com", "ghcr.io", "gitlab.com", "*.gitlab.com", "bitbucket.org",

        // .NET.
        "api.nuget.org", "*.nuget.org", "dot.net", "*.dot.net", "builds.dotnet.microsoft.com", "dotnetcli.azureedge.net",
        "dotnetcli.blob.core.windows.net", "aka.ms", "learn.microsoft.com",

        // JavaScript.
        "registry.npmjs.org", "*.npmjs.org", "registry.yarnpkg.com", "repo.yarnpkg.com", "nodejs.org", "*.nodejs.org",

        // Python.
        "pypi.org", "files.pythonhosted.org", "python.org", "*.python.org",

        // Rust.
        "crates.io", "*.crates.io", "static.rust-lang.org", "sh.rustup.rs", "*.rust-lang.org",

        // Go.
        "proxy.golang.org", "sum.golang.org", "go.dev", "*.go.dev", "golang.org",

        // Java and Ruby.
        "repo.maven.apache.org", "repo1.maven.org", "plugins.gradle.org", "services.gradle.org", "rubygems.org", "*.rubygems.org",

        // Operating system packages.
        "deb.debian.org", "security.debian.org", "archive.ubuntu.com", "security.ubuntu.com",

        // Model provider APIs.
        "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com", "api.mistral.ai", "api.deepseek.com",
        "openrouter.ai", "api.groq.com", "api.x.ai",
    ];

    #endregion

    #region Public Methods

    /// <summary>Whether a host is one of these. A listed name matches itself; <c>*.example.com</c> matches names under example.com.</summary>
    public static bool Contains(string host) => Matches(All, host);

    /// <summary>Whether a host matches an entry of a list in the same way.</summary>
    public static bool Matches(IReadOnlyList<string> list, string host) =>
        list.Any(entry => entry.StartsWith("*.", StringComparison.Ordinal)
            ? host.EndsWith(entry[1..], StringComparison.Ordinal) && host.Length > entry.Length - 1
            : host.Equals(entry, StringComparison.Ordinal));

    #endregion
}
