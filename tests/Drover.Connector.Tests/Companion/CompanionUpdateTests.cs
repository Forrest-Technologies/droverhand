namespace Drover.Connector.Tests.Companion;

public sealed class CompanionUpdateTests
{
    #region Tests

    [Theory]
    [InlineData("oversized")]
    [InlineData("cancelled")]
    [InlineData("refused")]
    public async Task A_failed_check_does_not_claim_the_install_is_current(string reason)
    {
        using var handler = new UpdateHandler((_, _) => reason switch
        {
            "oversized" => new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent($"[]{new string(' ', 3 * 1024 * 1024)}"),
            },
            "cancelled" => throw new OperationCanceledException(),
            _ => new HttpResponseMessage(HttpStatusCode.Forbidden),
        });
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(10, true, TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Unavailable);
        found.Download.Should().BeNull();
    }

    [Fact]
    public async Task A_preview_install_gets_the_newest_later_preview_and_a_fixed_repository_download()
    {
        using var handler = new UpdateHandler((request, _) =>
        {
            request.Headers.Authorization.Should().BeNull();
            request.Headers.Contains("Cookie").Should().BeFalse();
            request.RequestUri!.Query.Should().Contain("per_page=30").And.Contain("page=1");
            return Answer(new[]
            {
                Release(42, preview: true, browserDownload: "https://sample.invalid/changed.apk"),
                Release(50, preview: false),
                Release(47, preview: true),
            });
        });
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            40,
            preview: true,
            TestContext.Current.CancellationToken);

        found.Should().Be(new CompanionUpdate(
            CompanionUpdateKind.Available,
            "android-v0.1.47-preview.47",
            new Uri(
                "https://github.com/Forrest-Technologies/droverhand/releases/download/android-v0.1.47-preview.47/drover-companion-android-v0.1.47-preview.47.apk")));
    }

    [Fact]
    public async Task A_stable_install_pages_past_previews_and_finds_the_stable_asset()
    {
        var previews = Enumerable.Range(1, 100).Select(build => Release(build, preview: true)).ToArray();
        using var handler = new UpdateHandler((request, call) =>
        {
            request.RequestUri!.Query.Should().Contain("per_page=100").And.Contain($"page={call}");
            return call == 1 ? Answer(previews) : Answer(new[] { Release(120, preview: false) });
        });
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            100,
            preview: false,
            TestContext.Current.CancellationToken);

        found.Version.Should().Be("android-v0.1.120");
        handler.Calls.Should().Be(2);
    }

    [Fact]
    public async Task A_full_bounded_stable_search_does_not_claim_the_install_is_current()
    {
        var previews = Enumerable.Range(1, 100).Select(build => Release(build, preview: true)).ToArray();
        using var handler = new UpdateHandler((_, _) => Answer(previews));
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            100,
            preview: false,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Unavailable);
        handler.Calls.Should().Be(5);
    }

    [Fact]
    public async Task A_full_page_that_reaches_the_installed_stable_build_is_current_without_more_requests()
    {
        var releases = Enumerable.Range(1, 99)
            .Select(build => Release(build, preview: true))
            .Append(Release(100, preview: false))
            .ToArray();
        using var handler = new UpdateHandler((_, _) => Answer(releases));
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            100,
            preview: false,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Current);
        handler.Calls.Should().Be(1);
    }

    [Fact]
    public async Task Only_a_canonical_tag_with_its_exact_companion_asset_is_an_update()
    {
        using var handler = new UpdateHandler((_, _) => Answer(new[]
        {
            Release(30, preview: true, draft: true),
            Release(22, preview: true, tag: "android-v0.1.22-preview.023"),
            Release(23, preview: true, assetName: "drover-android-v0.1.23-preview.23.apk"),
            Release(24, preview: true, assetName: "drover-companion-android-v0.1.24-preview.24.apk.exe"),
        }));
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            20,
            preview: true,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Current);
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("null")]
    [InlineData("not json")]
    public async Task An_unreadable_answer_is_unavailable(string json)
    {
        using var handler = new UpdateHandler((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent(json),
        });
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            1,
            preview: true,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Unavailable);
    }

    [Fact]
    public async Task Properties_with_the_wrong_json_types_are_ignored()
    {
        using var handler = new UpdateHandler((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent("[{\"draft\":\"false\",\"prerelease\":true,\"tag_name\":42,\"assets\":{}}]"),
        });
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            1,
            preview: true,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Current);
    }

    [Fact]
    public async Task A_dropped_response_is_unavailable()
    {
        using var handler = new UpdateHandler((_, _) => throw new IOException("Sample dropped response."));
        using var transport = new HttpMessageInvoker(handler, disposeHandler: false);

        var found = await new CompanionUpdates(transport).Find(
            1,
            preview: true,
            TestContext.Current.CancellationToken);

        found.Kind.Should().Be(CompanionUpdateKind.Unavailable);
    }

    [Theory]
    [InlineData("http://github.com/Forrest-Technologies/droverhand/releases/download/a/a.apk")]
    [InlineData("https://sample.invalid/Forrest-Technologies/droverhand/releases/download/a/a.apk")]
    [InlineData("https://github.com/Other/droverhand/releases/download/a/a.apk")]
    public void Only_this_repository_can_supply_the_https_release_download(string address) =>
        CompanionUpdates.IsSafeDownload(new Uri(address)).Should().BeFalse();

    [Fact]
    public void The_canonical_companion_release_download_is_safe() =>
        CompanionUpdates.IsSafeDownload(new Uri(
                "https://github.com/Forrest-Technologies/droverhand/releases/download/android-v0.1.12/drover-companion-android-v0.1.12.apk"))
            .Should().BeTrue();

    #endregion

    #region Test Data

    private static object Release(
        int build,
        bool preview,
        string? tag = null,
        string? assetName = null,
        string? browserDownload = null,
        bool draft = false)
    {
        tag ??= preview ? $"android-v0.1.{build}-preview.{build}" : $"android-v0.1.{build}";
        assetName ??= $"drover-companion-{tag}.apk";
        return new
        {
            draft,
            prerelease = preview,
            tag_name = tag,
            assets = new[]
            {
                new
                {
                    name = assetName,
                    browser_download_url = browserDownload ?? $"https://github.com/sample/{assetName}",
                },
            },
        };
    }

    private static HttpResponseMessage Answer(object value) => new(HttpStatusCode.OK)
    {
        Content = JsonContent.Create(value),
    };

    #endregion
}


public sealed class UpdateHandler(Func<HttpRequestMessage, int, HttpResponseMessage> answer) : HttpMessageHandler
{
    #region Private Fields

    private int calls;

    #endregion

    #region Properties

    public int Calls => calls;

    #endregion

    #region Overrides

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var call = Interlocked.Increment(ref calls);
        return Task.FromResult(answer(request, call));
    }

    #endregion
}
