namespace Drover.Companion.Phone;

/// <summary>The result of asking GitHub whether this companion build has been replaced in its release channel.</summary>
public enum CompanionUpdateKind
{
    Current,
    Available,
    Unavailable,
}


/// <summary>An update check result. The download is present only for an available, validated companion APK.</summary>
public sealed record CompanionUpdate(
    CompanionUpdateKind Kind,
    string? Version = null,
    Uri? Download = null,
    string? Failure = null);


/// <summary>Finds signed companion APK releases published by this repository, without credentials.</summary>
public sealed class CompanionUpdates(HttpMessageInvoker transport)
{
    #region Constants

    public const string CouldNotCheckSentence = "GitHub could not be reached just now. Try again shortly.";

    private const int MaxAnswerBytes = 3 * 1024 * 1024;

    private const int MaxStablePages = 5;

    private const int PreviewPageSize = 30;

    private const int StablePageSize = 100;

    private const string RepositoryPath = "/Forrest-Technologies/droverhand/releases/download/";

    #endregion

    #region Public Methods

    /// <summary>Finds the newest later release in the same stable or preview channel as this installation.</summary>
    public async Task<CompanionUpdate> Find(long currentBuild, bool preview, CancellationToken cancellationToken = default)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(10));

        try
        {
            var pageSize = preview ? PreviewPageSize : StablePageSize;
            var pageCount = preview ? 1 : MaxStablePages;
            for (var page = 1; page <= pageCount; page++)
            {
                var address = new Uri(
                    $"https://api.github.com/repos/Forrest-Technologies/droverhand/releases?per_page={pageSize}&page={page}");
                using var request = new HttpRequestMessage(HttpMethod.Get, address);
                request.Headers.Accept.ParseAdd("application/vnd.github+json");
                request.Headers.UserAgent.ParseAdd("DroverHand-Companion");
                request.Headers.Add("X-GitHub-Api-Version", "2022-11-28");
                using var response = await transport.SendAsync(request, deadline.Token);

                if (!response.IsSuccessStatusCode)
                {
                    return new CompanionUpdate(CompanionUpdateKind.Unavailable);
                }

                using var answer = await Read(response.Content, deadline.Token);
                var (found, releases, reachedCurrent) = Find(answer.RootElement, currentBuild, preview);

                if (found.Kind is CompanionUpdateKind.Available)
                {
                    return found;
                }

                if (reachedCurrent || releases < pageSize)
                {
                    return new CompanionUpdate(CompanionUpdateKind.Current);
                }
            }

            return new CompanionUpdate(CompanionUpdateKind.Unavailable);
        }
        catch (Exception failure) when (failure is HttpRequestException
                                            or IOException
                                            or OperationCanceledException
                                            or JsonException
                                            or InvalidDataException
                                            or InvalidOperationException)
        {
            return new CompanionUpdate(CompanionUpdateKind.Unavailable, Failure: failure.GetType().Name);
        }
    }

    /// <summary>True only for the canonical companion APK of a release from this repository.</summary>
    public static bool IsSafeDownload(Uri? download)
    {
        if (download is not { IsAbsoluteUri: true, Scheme: "https", Host: "github.com", IsDefaultPort: true, UserInfo.Length: 0, Query.Length: 0, Fragment.Length: 0 }
            || !download.AbsolutePath.StartsWith(RepositoryPath, StringComparison.Ordinal))
        {
            return false;
        }

        var parts = download.AbsolutePath[RepositoryPath.Length..].Split('/');

        if (parts is not [var tag, var asset]
            || !TryReadBuild(tag, tag.Contains("-preview.", StringComparison.Ordinal), out var build)
            || tag != Tag(build, tag.Contains("-preview.", StringComparison.Ordinal)))
        {
            return false;
        }

        return asset == $"drover-companion-{tag}.apk";
    }

    #endregion

    #region Private Methods

    private static (CompanionUpdate Update, int Releases, bool ReachedCurrent) Find(
        JsonElement answer,
        long currentBuild,
        bool preview)
    {
        if (answer.ValueKind != JsonValueKind.Array)
        {
            throw new JsonException("The GitHub releases answer was not an array.");
        }

        var releases = 0;
        var reachedCurrent = false;

        CompanionUpdate? newest = null;

        foreach (var release in answer.EnumerateArray())
        {
            releases++;

            if (!TryReadRelease(release, preview, out var tag, out var build))
            {
                continue;
            }

            if (build <= currentBuild)
            {
                reachedCurrent = true;
                continue;
            }

            var assetName = $"drover-companion-{tag}.apk";

            if (HasAsset(release, assetName)
                && (newest?.Version is not { } newestVersion || build > Build(newestVersion)))
            {
                var download = new Uri($"https://github.com{RepositoryPath}{tag}/{assetName}");
                newest = new CompanionUpdate(CompanionUpdateKind.Available, tag, download);
            }
        }

        return (newest ?? new CompanionUpdate(CompanionUpdateKind.Current), releases, reachedCurrent);
    }

    private static bool TryReadRelease(JsonElement release, bool preview, out string tag, out long build)
    {
        tag = string.Empty;
        build = 0;

        if (release.ValueKind != JsonValueKind.Object
            || ReadBoolean(release, "draft") is not false
            || ReadBoolean(release, "prerelease") != preview
            || !release.TryGetProperty("tag_name", out var tagElement)
            || tagElement.ValueKind != JsonValueKind.String
            || tagElement.GetString() is not { } foundTag
            || !TryReadBuild(foundTag, preview, out build)
            || foundTag != Tag(build, preview))
        {
            return false;
        }

        tag = foundTag;
        return true;
    }

    private static bool? ReadBoolean(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? value.GetBoolean()
            : null;

    private static bool TryReadBuild(string tag, bool preview, out long build)
    {
        const string Prefix = "android-v0.1.";
        build = 0;

        if (!tag.StartsWith(Prefix, StringComparison.Ordinal))
        {
            return false;
        }

        var version = tag[Prefix.Length..];

        if (!preview)
        {
            return long.TryParse(version, out build) && build > 0;
        }

        var divider = version.IndexOf("-preview.", StringComparison.Ordinal);

        return divider > 0
            && long.TryParse(version[..divider], out build)
            && long.TryParse(version[(divider + "-preview.".Length)..], out var previewBuild)
            && build == previewBuild
            && build > 0;
    }

    private static bool HasAsset(JsonElement release, string assetName)
    {
        if (!release.TryGetProperty("assets", out var assets) || assets.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        foreach (var asset in assets.EnumerateArray())
        {
            if (asset.ValueKind != JsonValueKind.Object
                || !asset.TryGetProperty("name", out var name)
                || name.ValueKind != JsonValueKind.String)
            {
                continue;
            }

            if (name.GetString() == assetName)
            {
                return true;
            }
        }

        return false;
    }

    private static long Build(string tag)
    {
        _ = TryReadBuild(tag, tag.Contains("-preview.", StringComparison.Ordinal), out var build);
        return build;
    }

    private static string Tag(long build, bool preview) =>
        preview ? $"android-v0.1.{build}-preview.{build}" : $"android-v0.1.{build}";

    private static async Task<JsonDocument> Read(HttpContent content, CancellationToken cancellationToken)
    {
        await using var source = await content.ReadAsStreamAsync(cancellationToken);
        using var buffer = new MemoryStream();
        var bytes = new byte[8192];

        while (true)
        {
            var read = await source.ReadAsync(bytes, cancellationToken);

            if (read == 0)
            {
                break;
            }

            if (buffer.Length + read > MaxAnswerBytes)
            {
                throw new InvalidDataException("The GitHub releases answer was too large.");
            }

            await buffer.WriteAsync(bytes.AsMemory(0, read), cancellationToken);
        }

        buffer.Position = 0;
        return await JsonDocument.ParseAsync(buffer, cancellationToken: cancellationToken);
    }

    #endregion
}
