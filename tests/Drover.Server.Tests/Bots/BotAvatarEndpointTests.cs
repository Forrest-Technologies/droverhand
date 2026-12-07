namespace Drover.Server.Tests;

public sealed class BotAvatarServiceTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly ScriptedModelProvider model = new(new ScriptedModel());

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:Policy:Rules:MaxFileBytes"] = "4096",
    };

    #endregion

    #region Public Methods

    [Fact]
    public async Task Reencodes_uploaded_png_and_strips_metadata()
    {
        var (client, spaceId, bot) = await Bot("metadata");
        var secret = $"sample-key-{Guid.NewGuid():N}";
        var encoded = Png(12, 6);
        var original = encoded.Concat(Encoding.UTF8.GetBytes(secret)).ToArray();
        var uploaded = await Upload(client, spaceId, bot.Id, original);
        var served = await client.Get($"{Space(spaceId)}/files/{uploaded.Id}");
        var clean = await served.Content.ReadAsByteArrayAsync(Token);

        uploaded.ContentType.Should().Be("image/png");
        (uploaded.Width, uploaded.Height).Should().Be((6, 6));
        Encoding.UTF8.GetString(clean).Should().NotContain(secret);
        clean.Should().NotEqual(original);
        var cache = string.Join(' ', served.Headers.GetValues("Cache-Control"));
        cache.Should().Contain("private").And.Contain("max-age").And.NotContain("no-store");
        served.Headers.GetValues("X-Content-Type-Options").Should().Equal("nosniff");
    }

    [Fact]
    public async Task Rejects_svg_oversized_or_corrupt_avatar_upload()
    {
        var (client, spaceId, bot) = await Bot("invalid-picture");
        byte[][] attempts =
        [
            "<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>"u8.ToArray(),
            [1, 2, 3, 4],
            [.. Enumerable.Repeat((byte)1, 4097)],
        ];

        foreach (var bytes in attempts)
        {
            (await client.PostContent(
                $"{Space(spaceId)}/bots/{bot.Id}/look/picture",
                new ByteArrayContent(bytes))).IsSuccessStatusCode.Should().BeFalse();
        }
    }

    [Fact]
    public async Task Delete_clears_file_id_and_removes_blob_after_commit()
    {
        var (client, spaceId, bot) = await Bot("remove-picture");
        var picture = await Upload(client, spaceId, bot.Id, Png(8, 8));
        await SetAvatar(client, spaceId, bot.Id, picture.Id);

        await SetAvatar(client, spaceId, bot.Id, null);

        (await Definition(client, spaceId, bot.Id)).Avatar.FileId.Should().BeNull();
        (await client.Get($"{Space(spaceId)}/files/{picture.Id}")).StatusCode
            .Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(model);

    #endregion

    #region Private Helpers

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, Guid SpaceId, BotSummary Bot)> Bot(string name)
    {
        var (email, password, _, spaceId) = await SeedPerson(name);
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        var connection = await Read<ModelConnectionSummary>(
            await client.Post(
                $"{Space(spaceId)}/model-connections",
                new CreateModelConnectionRequest(
                    ScriptedModelProvider.ConnectionKind,
                    "Scripted",
                    null,
                    null,
                    "scripted")));
        var bot = await Read<BotSummary>(
            await client.Post(
                $"{Space(spaceId)}/bots",
                new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)));
        return (client, spaceId, bot);
    }

    private static async Task<FileResponse> Upload(ApiClient client, Guid spaceId, Guid botId, byte[] bytes)
    {
        var response = await client.PostContent(
            $"{Space(spaceId)}/bots/{botId}/look/picture",
            new ByteArrayContent(bytes));
        response.StatusCode.Should().Be(HttpStatusCode.Created, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<FileResponse>(Token))!;
    }

    private static async Task SetAvatar(ApiClient client, Guid spaceId, Guid botId, Guid? fileId)
    {
        (await client.Put($"{Space(spaceId)}/bots/{botId}/definition", AvatarChange(fileId)))
            .StatusCode.Should().Be(HttpStatusCode.OK);
    }

    private static async Task<BotDetail> Definition(ApiClient client, Guid spaceId, Guid botId) =>
        await Read<BotDetail>(await client.Get($"{Space(spaceId)}/bots/{botId}/definition"));

    private static UpdateBotRequest AvatarChange(Guid? fileId) =>
        new(null, null, new BotAvatarBody(null, fileId), null, null, null, null, null, null, null, null, null, null);

    private static async Task<T> Read<T>(HttpResponseMessage response)
    {
        response.IsSuccessStatusCode.Should().BeTrue(await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static byte[] Png(int width, int height)
    {
        using var bitmap = new SKBitmap(width, height, SKColorType.Bgra8888, SKAlphaType.Premul);
        bitmap.Erase(SKColors.Teal);
        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded.ToArray();
    }

    #endregion
}

public sealed class BotAvatarEndpointTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string ImageModel = "look-model";

    private readonly FixedImageGenerator generator = new();

    private readonly ScriptedModelProvider model = new(new ScriptedModel());

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:Policy:Rules:MaxFileBytes"] = "4096",
    };

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_generated_option_is_not_stored_until_a_person_picks_it()
    {
        var (client, _, spaceId) = await SeedOwner("generated");
        var bot = await CreateBot(client, spaceId, withImageModel: true);

        var generated = await Read<GeneratedBotLookOptions>(
            await client.Post(
                $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
                new GenerateBotLookRequest("a cheerful made-up robot in a square portrait", 2)));
        generator.Calls.Should().Be(2);

        await using (var scope = Services.CreateAsyncScope())
        {
            scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, Guid.NewGuid());
            await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
            var db = scope.ServiceProvider.GetRequiredService<DroverDbContext>();
            (await db.Files.CountAsync(file => file.BotId == bot.Id, Token)).Should().Be(0);
            var calls = await db.UsageRecords.CountAsync(
                usage => usage.BotId == bot.Id && usage.RunId == null,
                Token);
            calls.Should().Be(2);
        }

        var chosen = await Upload(client, spaceId, bot.Id, Convert.FromBase64String(generated.Options[0].Data));
        await SetAvatar(client, spaceId, bot.Id, chosen.Id);
        (await Definition(client, spaceId, bot.Id)).Avatar.FileId.Should().Be(chosen.Id);
    }

    [Fact]
    public async Task The_description_can_choose_a_red_background()
    {
        var (client, _, spaceId) = await SeedOwner("red-background");
        var bot = await CreateBot(client, spaceId, withImageModel: true);
        generator.Background = SKColors.Red;

        var generated = await Read<GeneratedBotLookOptions>(
            await client.Post(
                $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
                new GenerateBotLookRequest("a humanoid hammer on a red background", 1)
                {
                    TransparentBackground = false,
                }));

        generator.Prompt.Should().Contain("red background").And.NotContain("magenta");
        using var picture = SKBitmap.Decode(Convert.FromBase64String(generated.Options.Single().Data));
        picture.GetPixel(0, 0).Should().Be(SKColors.Red);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(null)]
    public async Task Keyed_picture_options_remove_the_background(bool? transparentBackground)
    {
        var (client, _, spaceId) = await SeedOwner("cutout-background");
        var bot = await CreateBot(client, spaceId, withImageModel: true);
        generator.Background = SKColors.Magenta;

        var generated = await Read<GeneratedBotLookOptions>(
            await client.Post(
                $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
                new GenerateBotLookRequest("a made-up robot", 1) { TransparentBackground = transparentBackground }));

        generator.Prompt.Should().Contain("magenta");
        using var picture = SKBitmap.Decode(Convert.FromBase64String(generated.Options.Single().Data));
        picture.GetPixel(0, 0).Alpha.Should().Be(0);
        picture.GetPixel(8, 8).Should().Be(SKColors.Black);
    }

    [Fact]
    public async Task A_picture_without_a_backdrop_is_returned_with_a_note()
    {
        const string Description = "A made-up robot with a sample paper hat";
        var (client, _, spaceId) = await SeedOwner("failed-cutout");
        var bot = await CreateBot(client, spaceId, withImageModel: true);
        generator.FullFrame = true;

        var generated = await Read<GeneratedBotLookOptions>(
            await client.Post(
                $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
                new GenerateBotLookRequest(Description, 1) { TransparentBackground = true }));

        var option = generated.Options.Single();
        option.Note.Should().Be("The background could not be removed, so the picture keeps it.");
        using var picture = SKBitmap.Decode(Convert.FromBase64String(option.Data));
        picture.Pixels.Should().OnlyContain(pixel => pixel.Alpha == 255);
        picture.GetPixel(0, 0).Should().Be(SKColors.Red);
        picture.GetPixel(15, 0).Should().Be(SKColors.Lime);
        picture.GetPixel(15, 15).Should().Be(SKColors.Blue);

        var warning = Logs.Entries.Should().ContainSingle(entry => entry.Level == LogLevel.Warning
            && entry.Category.EndsWith(nameof(BotLookGenerationService), StringComparison.Ordinal)
            && entry.Text.Contains("Bot picture cutout failed", StringComparison.Ordinal)).Which;
        warning.Text.Should().Contain("failed at border").And.Contain("Border median #")
            .And.Contain("match share").And.NotContain(Description).And.NotContain(option.Data);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task Native_transparency_skips_the_key_and_displays_an_opaque_result(bool returnsAlpha)
    {
        var (client, _, spaceId) = await SeedOwner("native-background");
        var bot = await CreateBot(client, spaceId, withImageModel: true);
        generator.SupportsTransparency = true;
        generator.Background = returnsAlpha ? SKColors.Transparent : SKColors.Magenta;

        var generated = await Read<GeneratedBotLookOptions>(
            await client.Post(
                $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
                new GenerateBotLookRequest("a made-up robot", 1) { TransparentBackground = true }));

        generator.NativeTransparencyRequested.Should().BeTrue();
        generator.Prompt.Should().Contain("Leave the background transparent").And.NotContain("magenta");
        var option = generated.Options.Single();
        option.Note.Should().Be(returnsAlpha ? null : "The background could not be removed, so the picture keeps it.");
        using var picture = SKBitmap.Decode(Convert.FromBase64String(option.Data));
        picture.GetPixel(0, 0).Alpha.Should().Be(returnsAlpha ? (byte)0 : (byte)255);
        picture.GetPixel(8, 8).Should().Be(SKColors.Black);
    }

    [Fact]
    public async Task A_picture_from_another_space_cannot_be_set_as_a_bots_look()
    {
        var (alice, _, aliceSpace) = await SeedOwner("alice-avatar");
        var (bob, _, bobSpace) = await SeedOwner("bob-avatar");
        var aliceBot = await CreateBot(alice, aliceSpace);
        var bobBot = await CreateBot(bob, bobSpace);
        var picture = await Upload(alice, aliceSpace, aliceBot.Id, Png(6, 4));

        var refused = await bob.Put(
            $"{Space(bobSpace)}/bots/{bobBot.Id}/definition",
            AvatarChange(picture.Id));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
    }

    [Fact]
    public async Task A_file_that_is_not_a_picture_is_refused()
    {
        var (client, _, spaceId) = await SeedOwner("not-picture");
        var bot = await CreateBot(client, spaceId);
        var text = await client.PostContent(
            $"{Space(spaceId)}/bots/{bot.Id}/look/picture",
            new ByteArrayContent("<html>not a picture</html>"u8.ToArray()));

        text.StatusCode.Should().Be(HttpStatusCode.UnprocessableEntity);
    }

    [Fact]
    public async Task A_conversation_attachment_cannot_be_set_as_a_bots_look()
    {
        var (client, _, spaceId) = await SeedOwner("attachment-look");
        var bot = await CreateBot(client, spaceId);
        await AllowPictures(spaceId, bot.ModelConnectionId, bot.Model);
        var thread = await Read<ThreadSummary>(
            await client.Put($"{Space(spaceId)}/bots/{bot.Id}/main-thread"));
        var posted = await client.PostContent(
            $"{Space(spaceId)}/threads/{thread.Id}/files?name=square.png",
            new ByteArrayContent(Png(8, 8)));
        posted.StatusCode.Should().Be(HttpStatusCode.Created, await posted.Content.ReadAsStringAsync(Token));
        var attachment = (await posted.Content.ReadFromJsonAsync<FileResponse>(Token))!;
        (attachment.Width, attachment.Height).Should().Be((8, 8), "a raw attachment is square and readable");

        var refused = await client.Put(
            $"{Space(spaceId)}/bots/{bot.Id}/definition",
            AvatarChange(attachment.Id));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Definition(client, spaceId, bot.Id)).Avatar.FileId.Should().BeNull(
            "only a cleaned bot picture may become a look");
        var served = await client.Get($"{Space(spaceId)}/files/{attachment.Id}");
        string.Join(' ', served.Headers.GetValues("Cache-Control")).Should().NotContain(
            "max-age",
            "a conversation attachment keeps asking the server");
    }

    [Fact]
    public async Task More_options_than_the_policy_allows_are_refused()
    {
        var (client, _, spaceId) = await SeedOwner("many-options");
        var bot = await CreateBot(client, spaceId, withImageModel: true);

        var refused = await client.Post(
            $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
            new GenerateBotLookRequest("a made-up face", 5));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token)).Should().Contain("at most 4 generated pictures");
        generator.Calls.Should().Be(0);
    }

    [Fact]
    public async Task Generate_without_an_image_model_names_what_is_missing()
    {
        var (client, _, spaceId) = await SeedOwner("missing-image-model");
        var bot = await CreateBot(client, spaceId);
        var offer = await Read<BotLookOffer>(
            await client.Get($"{Space(spaceId)}/bots/{bot.Id}/look/options"));
        var refused = await client.Post(
            $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
            new GenerateBotLookRequest("a made-up robot", 1));

        offer.HasImageModel.Should().BeFalse();
        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token)).Should().Contain(
            "needs a model that makes images");
    }

    [Fact]
    public async Task A_real_named_persons_likeness_is_refused_with_a_sentence()
    {
        var (client, _, spaceId) = await SeedOwner("named-person");
        var bot = await CreateBot(client, spaceId, withImageModel: true);

        var refused = await client.Post(
            $"{Space(spaceId)}/bots/{bot.Id}/look/generate",
            new GenerateBotLookRequest("a realistic portrait of Ada Lovelace", 1));

        refused.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await refused.Content.ReadAsStringAsync(Token)).Should().Contain(
            "cannot generate a likeness of a real, named person");
        generator.Calls.Should().Be(0);
    }

    [Fact]
    public async Task Member_cannot_upload_or_delete_bot_avatar_and_gets_403()
    {
        var (owner, _, spaceId) = await SeedOwner("avatar-role");
        var (email, password, _) = await SeedMember(spaceId, "avatar-member", MembershipRole.Member);
        var member = NewClient();
        (await member.SignIn(email, password)).EnsureSuccessStatusCode();
        var bot = await CreateBot(owner, spaceId);
        var upload = $"{Space(spaceId)}/bots/{bot.Id}/look/picture";

        (await member.PostContent(upload, new ByteArrayContent(Png(4, 4)))).StatusCode
            .Should().Be(HttpStatusCode.Forbidden);
        (await member.Delete($"{Space(spaceId)}/bots/{bot.Id}/look")).StatusCode
            .Should().Be(HttpStatusCode.Forbidden);
    }

    [Fact]
    public async Task Other_space_gets_404_when_fetching_bot_avatar()
    {
        var (alice, _, aliceSpace) = await SeedOwner("avatar-download-a");
        var (bob, _, bobSpace) = await SeedOwner("avatar-download-b");
        var bot = await CreateBot(alice, aliceSpace);
        var picture = await Upload(alice, aliceSpace, bot.Id, Png(4, 4));
        await SetAvatar(alice, aliceSpace, bot.Id, picture.Id);

        (await bob.Get($"{Space(aliceSpace)}/files/{picture.Id}")).StatusCode
            .Should().Be(HttpStatusCode.NotFound);
        (await bob.Get($"{Space(bobSpace)}/bots/{bot.Id}/look/options")).StatusCode
            .Should().Be(HttpStatusCode.NotFound);
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services
            .AddSingleton<IModelClientProvider>(model)
            .AddSingleton<IModelImageGenerator>(generator);

    #endregion

    #region Private Helpers

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, Guid UserId, Guid SpaceId)> SeedOwner(string name)
    {
        var (email, password, userId, spaceId) = await SeedPerson(name);
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return (client, userId, spaceId);
    }

    private async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId, bool withImageModel = false)
    {
        var connection = await Read<ModelConnectionSummary>(
            await client.Post(
                $"{Space(spaceId)}/model-connections",
                new CreateModelConnectionRequest(
                    ScriptedModelProvider.ConnectionKind,
                    "Scripted",
                    null,
                    null,
                    "scripted")));
        if (withImageModel)
        {
            await using var scope = Services.CreateAsyncScope();
            var provider = scope.ServiceProvider;
            provider.GetRequiredService<TenantContext>().Set(spaceId, Guid.NewGuid());
            await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
            provider.GetRequiredService<DroverDbContext>().ModelCatalog.Add(
                new ModelCatalogEntry
                {
                    ModelConnectionId = connection.Id,
                    Model = ImageModel,
                    DisplayName = ImageModel,
                    Capabilities = new ModelCapabilities { ImageGeneration = true },
                });
            await work.Commit(Token);
        }

        return await Read<BotSummary>(
            await client.Post(
                $"{Space(spaceId)}/bots",
                new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)));
    }

    private async Task AllowPictures(Guid spaceId, Guid connectionId, string model)
    {
        await using var scope = Services.CreateAsyncScope();
        var provider = scope.ServiceProvider;
        provider.GetRequiredService<TenantContext>().Set(spaceId, Guid.NewGuid());
        await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
        provider.GetRequiredService<DroverDbContext>().ModelCatalog.Add(
            new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = model,
                DisplayName = model,
                Capabilities = new ModelCapabilities { Vision = true },
            });
        await work.Commit(Token);
    }

    private static async Task<FileResponse> Upload(
        ApiClient client,
        Guid spaceId,
        Guid botId,
        byte[] bytes)
    {
        var response = await client.PostContent(
            $"{Space(spaceId)}/bots/{botId}/look/picture",
            new ByteArrayContent(bytes));
        response.StatusCode.Should().Be(HttpStatusCode.Created, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<FileResponse>(Token))!;
    }

    private static async Task SetAvatar(ApiClient client, Guid spaceId, Guid botId, Guid fileId)
    {
        var response = await client.Put(
            $"{Space(spaceId)}/bots/{botId}/definition",
            AvatarChange(fileId));
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
    }

    private static async Task<BotDetail> Definition(ApiClient client, Guid spaceId, Guid botId) =>
        (await (await client.Get($"{Space(spaceId)}/bots/{botId}/definition"))
            .Content.ReadFromJsonAsync<BotDetail>(Token))!;

    private static UpdateBotRequest AvatarChange(Guid? fileId) =>
        new(
            null,
            null,
            new BotAvatarBody(null, fileId),
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null,
            null);

    private static async Task<T> Read<T>(HttpResponseMessage response)
    {
        response.IsSuccessStatusCode.Should().BeTrue(await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static byte[] Png(int width, int height)
    {
        using var bitmap = new SKBitmap(width, height, SKColorType.Bgra8888, SKAlphaType.Premul);
        bitmap.Erase(SKColors.CornflowerBlue);
        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded.ToArray();
    }

    #endregion

    #region Nested Types

    private sealed class FixedImageGenerator : IModelImageGenerator
    {
        #region Properties

        public string Kind => ScriptedModelProvider.ConnectionKind;

        public Uri FixedAddress { get; } = new("https://images.example.test");

        public int Calls { get; private set; }

        public SKColor Background { get; set; } = SKColors.CornflowerBlue;

        public bool FullFrame { get; set; }

        public bool SupportsTransparency { get; set; }

        public bool NativeTransparencyRequested { get; private set; }

        public string? Prompt { get; private set; }

        #endregion

        #region Interface Implementations

        public bool SupportsTransparentBackground(string model) => SupportsTransparency;

        public Task<ModelImageResult> Generate(
            ModelEndpoint connection,
            string? apiKey,
            ModelImageRequest request,
            CancellationToken cancellationToken)
        {
            Calls++;
            Prompt = request.Prompt;
            NativeTransparencyRequested = request.TransparentBackground;
            using var bitmap = new SKBitmap(16, 16, SKColorType.Bgra8888, SKAlphaType.Premul);
            if (FullFrame)
            {
                bitmap.Erase(SKColors.Red);
                bitmap.Erase(SKColors.Lime, new SKRectI(8, 0, 16, 8));
                bitmap.Erase(SKColors.Blue, new SKRectI(8, 8, 16, 16));
                bitmap.Erase(SKColors.White, new SKRectI(0, 8, 8, 16));
            }
            else
            {
                bitmap.Erase(Background);
                bitmap.Erase(SKColors.Black, new SKRectI(4, 4, 12, 12));
                if (NativeTransparencyRequested && Background.Alpha == 255)
                {
                    bitmap.SetPixel(2, 2, SKColors.Transparent);
                }
            }

            using var image = SKImage.FromBitmap(bitmap);
            using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
            return Task.FromResult(
                new ModelImageResult(encoded.ToArray(), "image/png", ImageModel)
                {
                    Usage = new ModelImageUsage
                    {
                        InputTokens = 3,
                        OutputTokens = 5,
                        Cost = 0.02m,
                    },
                });
        }

        #endregion
    }

    #endregion
}

public sealed class HostedBotAvatarTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private readonly ScriptedModelProvider model = new(new ScriptedModel());

    #endregion

    #region Properties

    protected override IReadOnlyDictionary<string, string?> Settings
    {
        get
        {
            var settings = new Dictionary<string, string?>(base.Settings)
            {
                ["DROVER_POLICY"] = DeploymentPolicy.HostedName,
            };

            foreach (var (key, value) in KeyRingCertificate.Settings)
            {
                settings[key] = value;
            }

            return settings;
        }
    }

    #endregion

    #region Public Methods

    [Fact]
    public async Task A_large_photo_under_the_file_limit_is_kept_as_a_bounded_square()
    {
        var (client, spaceId) = await SeedOwner("large-photo");
        var bot = await CreateBot(client, spaceId);
        var photo = NoiseJpeg(4000, 3000);
        photo.Length.Should().BeLessThan(DeploymentPolicy.HostedMaxFileBytes);

        var uploaded = await Upload(client, spaceId, bot.Id, photo);

        (uploaded.Width, uploaded.Height).Should().Be((BotPicture.Edge, BotPicture.Edge));
        uploaded.Size.Should().BeLessThan(photo.Length);
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(model);

    #endregion

    #region Private Helpers

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private async Task<(ApiClient Client, Guid SpaceId)> SeedOwner(string name)
    {
        var (email, password, _, spaceId) = await SeedPerson(name);
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return (client, spaceId);
    }

    private async Task<BotSummary> CreateBot(ApiClient client, Guid spaceId)
    {
        var connection = await Read<ModelConnectionSummary>(
            await client.Post(
                $"{Space(spaceId)}/model-connections",
                new CreateModelConnectionRequest(
                    ScriptedModelProvider.ConnectionKind,
                    "Scripted",
                    null,
                    null,
                    "scripted")));
        return await Read<BotSummary>(
            await client.Post(
                $"{Space(spaceId)}/bots",
                new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)));
    }

    private static async Task<FileResponse> Upload(
        ApiClient client,
        Guid spaceId,
        Guid botId,
        byte[] bytes)
    {
        var response = await client.PostContent(
            $"{Space(spaceId)}/bots/{botId}/look/picture",
            new ByteArrayContent(bytes));
        response.StatusCode.Should().Be(HttpStatusCode.Created, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<FileResponse>(Token))!;
    }

    private static byte[] NoiseJpeg(int width, int height)
    {
        var random = new Random(877);
        using var tile = new SKBitmap(64, 64, SKColorType.Bgra8888, SKAlphaType.Premul);
        for (var y = 0; y < tile.Height; y++)
        {
            for (var x = 0; x < tile.Width; x++)
            {
                tile.SetPixel(
                    x,
                    y,
                    new SKColor((byte)random.Next(256), (byte)random.Next(256), (byte)random.Next(256)));
            }
        }

        using var bitmap = new SKBitmap(width, height, SKColorType.Bgra8888, SKAlphaType.Premul);
        using (var canvas = new SKCanvas(bitmap))
        {
            for (var y = 0; y < height; y += tile.Height)
            {
                for (var x = 0; x < width; x += tile.Width)
                {
                    canvas.DrawBitmap(tile, x, y, new SKSamplingOptions(SKFilterMode.Nearest, SKMipmapMode.None));
                }
            }

            canvas.Flush();
        }

        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Jpeg, 40);
        return encoded.ToArray();
    }

    private static async Task<T> Read<T>(HttpResponseMessage response)
    {
        response.IsSuccessStatusCode.Should().BeTrue(await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
