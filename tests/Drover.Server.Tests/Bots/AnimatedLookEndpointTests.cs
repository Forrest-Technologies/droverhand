namespace Drover.Server.Tests;

/// <summary>
/// The public retirement of sprite animation and the retained behavior of its legacy job service.
/// </summary>
public sealed class AnimatedLookEndpointTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string ImageModel = "look-model";

    private const string PlainModel = "plain-model";

    private readonly AnimatedImageGenerator generator = new();

    private readonly ScriptedModelProvider model = new(new ScriptedModel());

    #endregion

    #region Public Methods

    [Fact]
    public async Task The_public_api_retires_animation_and_preserves_a_saved_sheet_when_editing_the_picture()
    {
        var (client, userId, spaceId) = await SeedOwner("retired-animation");
        var bot = await CreateBot(client, spaceId);
        var look = $"{Space(spaceId)}/bots/{bot.Id}/look";
        var definition = $"{Space(spaceId)}/bots/{bot.Id}/definition";
        var sheet = await UploadSheet(spaceId, userId, bot.Id, Png(256, 128));

        (await client.PostContent($"{look}/sheet", new ByteArrayContent(Png(256, 128)))).StatusCode
            .Should().Be(HttpStatusCode.Gone);
        (await client.Post($"{look}/animation", new StartLookJobRequest("A sample robot", null, null))).StatusCode
            .Should().Be(HttpStatusCode.Gone);
        (await client.Get($"{look}/animation/job")).StatusCode.Should().Be(HttpStatusCode.Gone);
        (await client.Post($"{look}/animation/job/accept", null)).StatusCode.Should().Be(HttpStatusCode.Gone);
        (await client.Put(definition, AvatarChange(sheet, ValidSheet()))).StatusCode.Should().Be(HttpStatusCode.Gone);

        (await SetLegacyLook(spaceId, userId, bot.Id, AvatarChange(sheet, ValidSheet()))).Problem.Should().BeNull();
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));
        var update = AvatarChange(null, null) with { Avatar = new BotAvatarBody(null, picture.Id) };
        var saved = await Read<BotDetail>(await client.Put(definition, update));

        saved.Avatar.FileId.Should().Be(picture.Id);
        saved.Avatar.SheetFileId.Should().Be(sheet);
        (await client.Get($"{Space(spaceId)}/files/{sheet}")).StatusCode.Should().Be(HttpStatusCode.OK);
        generator.Requests.Should().BeEmpty();
    }

    [Fact]
    public async Task A_described_look_is_made_from_one_drawing_and_changes_the_bot_only_when_accepted()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-describe");
        var bot = await CreateBot(client, spaceId);
        var description = "a cheerful made-up robot";

        var started = await OpenJob(spaceId, userId, bot.Id, new StartLookJobRequest(description, null, null));

        started.Job!.Status.Should().Be(LookJobStatuses.Working, "the service does not wait for the look");
        var job = await Finished(spaceId, userId, bot.Id);
        job.Status.Should().Be(LookJobStatuses.Ready, job.Problem);
        job.Note.Should().BeNull();
        job.Sheet!.States.Keys.Should().BeEquivalentTo(BotLookStates.All);
        var asked = generator.Requests.Should().ContainSingle("every pose comes from one drawing, so it is one character").Which;
        asked.Prompt.Should().Contain(description).And.Contain("3 by 3 grid");
        asked.Model.Should().Be(ImageModel);
        asked.Reference.Should().BeNull();
        (await client.Get($"{Space(spaceId)}/files/{job.SheetFileId}")).StatusCode.Should().Be(HttpStatusCode.OK);
        (await Definition(client, spaceId, bot.Id)).Avatar.SheetFileId.Should().BeNull("nothing is accepted yet");

        var kept = (await Legacy(spaceId, userId, jobs => jobs.Accept(bot.Id, userId, Token))).Detail!;

        kept.Avatar.FileId.Should().Be(job.PictureFileId);
        kept.Avatar.SheetFileId.Should().Be(job.SheetFileId);
        kept.Avatar.Sheet!.States.Keys.Should().BeEquivalentTo(BotLookStates.All);
        var thinking = kept.Avatar.Sheet.States[BotLookStates.Thinking];
        thinking.Select(key => (key.X, key.Y, key.Turn)).Distinct().Count()
            .Should().BeGreaterThan(1, "the bot keeps where each key puts the head, so the client can move it there");
        thinking.Should().BeEquivalentTo(job.Sheet.States[BotLookStates.Thinking], "and keeps it as the job made it");
        kept.Avatar.Sheet.States.Values.SelectMany(keys => keys).Should().OnlyContain(key => key.Zoom > 0);
        (await Legacy(spaceId, userId, jobs => jobs.Find(bot.Id, Token))).Should().BeNull("an accepted job is finished");
        (await Files(spaceId, bot.Id)).Should().Be(2L, "the sheet and its still picture");
        (await Cutout(client, spaceId, kept.Avatar.FileId!.Value)).Should().BeTrue("the background is removed");
    }

    [Fact]
    public async Task A_look_from_a_picture_sends_the_picture_to_a_model_that_keeps_it()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-picture");
        var bot = await CreateBot(client, spaceId);
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));

        await Start(spaceId, userId, bot.Id, new StartLookJobRequest(null, null, picture.Id));
        var job = await Finished(spaceId, userId, bot.Id);

        job.Status.Should().Be(LookJobStatuses.Ready, job.Problem);
        job.Note.Should().BeNull();
        var asked = generator.Requests.Should().ContainSingle().Which;
        asked.Reference.Should().NotBeNull("the model draws the character of this picture");
        asked.Prompt.Should().Contain("attached picture");
    }

    [Fact]
    public async Task A_model_that_cannot_keep_a_picture_is_not_asked_and_the_picture_is_moved_instead()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-plain");
        var bot = await CreateBot(client, spaceId);
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));
        var offer = await Read<BotLookOffer>(await client.Get($"{Space(spaceId)}/bots/{bot.Id}/look/options"));
        var plain = offer.ImageModels.Single(candidate => candidate.Model == PlainModel);
        plain.KeepsPicture.Should().BeFalse();
        offer.ImageModels.Single(candidate => candidate.Model == ImageModel).KeepsPicture.Should().BeTrue();

        await Start(
            spaceId,
            userId,
            bot.Id,
            new StartLookJobRequest(null, null, picture.Id) { ConnectionId = plain.ConnectionId, Model = plain.Model });
        var job = await Finished(spaceId, userId, bot.Id);

        job.Status.Should().Be(LookJobStatuses.Ready, job.Problem);
        job.Note.Should().Contain("cannot copy a picture");
        job.Sheet!.States.Keys.Should().BeEquivalentTo(BotLookStates.All);
        generator.Requests.Should().BeEmpty("a drawing from this model would be a different character");
    }

    [Fact]
    public async Task Poses_that_cannot_be_used_are_drawn_once_more_and_then_the_picture_is_moved_or_the_job_fails()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-scenery");
        var bot = await CreateBot(client, spaceId);
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));
        generator.DrawsScenery = true;

        await Start(spaceId, userId, bot.Id, new StartLookJobRequest(null, null, picture.Id));
        var moved = await Finished(spaceId, userId, bot.Id);

        moved.Status.Should().Be(LookJobStatuses.Ready, moved.Problem);
        moved.Note.Should().Contain("moves the picture instead");
        generator.Requests.Should().HaveCount(2);

        await Start(spaceId, userId, bot.Id, new StartLookJobRequest("a made-up robot", null, null));
        var failed = await Finished(spaceId, userId, bot.Id);

        failed.Status.Should().Be(LookJobStatuses.Failed);
        failed.Problem.Should().Contain("flat background").And.EndWith("Try again, or choose another image model.");
        failed.SheetFileId.Should().BeNull();
        generator.Requests.Should().HaveCount(4);
        (await Files(spaceId, bot.Id)).Should().Be(1L, "the look the first job made was replaced and removed");
        (await Legacy(spaceId, userId, jobs => jobs.Accept(bot.Id, userId, Token))).Problem.Should().NotBeNull();
    }

    [Fact]
    public async Task Discarding_removes_what_the_job_made_and_keeps_the_bots_own_picture()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-discard");
        var bot = await CreateBot(client, spaceId);
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));
        await Start(spaceId, userId, bot.Id, new StartLookJobRequest(null, null, picture.Id));
        (await Finished(spaceId, userId, bot.Id)).Status.Should().Be(LookJobStatuses.Ready);
        (await Files(spaceId, bot.Id)).Should().Be(3L);

        (await client.Delete($"{Space(spaceId)}/bots/{bot.Id}/look/animation/job")).StatusCode
            .Should().Be(HttpStatusCode.NoContent);

        (await Files(spaceId, bot.Id)).Should().Be(1L, "only the picture that was already stored remains");
        (await Legacy(spaceId, userId, jobs => jobs.Find(bot.Id, Token))).Should().BeNull();
        (await client.Delete($"{Space(spaceId)}/bots/{bot.Id}/look/animation/job")).StatusCode.Should().Be(HttpStatusCode.NotFound);
        (await Definition(client, spaceId, bot.Id)).Avatar.SheetFileId.Should().BeNull();
    }

    [Fact]
    public async Task A_job_lost_with_its_server_is_reported_as_failed()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-lost");
        var bot = await CreateBot(client, spaceId);
        await using (var scope = Services.CreateAsyncScope())
        {
            var provider = scope.ServiceProvider;
            provider.GetRequiredService<TenantContext>().Set(spaceId, userId);
            await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
            provider.GetRequiredService<DroverDbContext>().LookJobs.Add(new LookJob
            {
                SpaceId = spaceId,
                BotId = bot.Id,
                StartedByUserId = userId,
                Status = LookJobStatuses.Working,
                Step = LookJobSteps.Drawing,
                Description = "a made-up robot",
                CreatedAt = DateTimeOffset.UtcNow.AddHours(-1),
                UpdatedAt = DateTimeOffset.UtcNow.AddHours(-1),
            });
            await work.Commit(Token);
        }

        var job = (await Legacy(spaceId, userId, jobs => jobs.Find(bot.Id, Token)))!;

        job.Status.Should().Be(LookJobStatuses.Failed);
        job.Problem.Should().Be("The server stopped while this look was being made. Start it again.");
    }

    [Fact]
    public async Task A_job_is_not_seen_from_another_space()
    {
        var (alice, aliceId, aliceSpace) = await SeedOwner("animated-job-a");
        var (bob, _, _) = await SeedOwner("animated-job-b");
        var aliceBot = await CreateBot(alice, aliceSpace);
        await Start(aliceSpace, aliceId, aliceBot.Id, new StartLookJobRequest("a made-up robot", null, null));
        (await Finished(aliceSpace, aliceId, aliceBot.Id)).Status.Should().Be(LookJobStatuses.Ready);

        (await bob.Get($"{Space(aliceSpace)}/bots/{aliceBot.Id}/look/animation/job")).IsSuccessStatusCode.Should().BeFalse();
        (await bob.Delete($"{Space(aliceSpace)}/bots/{aliceBot.Id}/look/animation/job")).IsSuccessStatusCode.Should().BeFalse();
        (await bob.Post($"{Space(aliceSpace)}/bots/{aliceBot.Id}/look/animation/job/accept", null)).IsSuccessStatusCode
            .Should().BeFalse();
        (await Finished(aliceSpace, aliceId, aliceBot.Id)).Status.Should().Be(LookJobStatuses.Ready);
    }

    [Fact]
    public async Task A_sheet_over_a_policy_rule_is_refused_with_the_rule_named()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-over-rule");
        var bot = await CreateBot(client, spaceId);
        var sheet = await UploadSheet(spaceId, userId, bot.Id, Png(320, 320));
        var description = ValidSheet();
        var states = description.States.ToDictionary(entry => entry.Key, entry => entry.Value);
        states[BotLookStates.Thinking] =
        [
            .. Enumerable.Range(0, 25).Select(index => new SpriteFrameBody(index, 200)),
        ];
        description = description with { States = states };

        var refused = await SetLegacyLook(spaceId, userId, bot.Id, AvatarChange(sheet, description));

        refused.Problem.Should().Contain("MaxLookFramesPerState");
        (await Definition(client, spaceId, bot.Id)).Avatar.SheetFileId.Should().BeNull();
    }

    [Fact]
    public async Task A_sheet_from_another_space_cannot_be_set()
    {
        var (alice, aliceId, aliceSpace) = await SeedOwner("animated-sheet-a");
        var (bob, bobId, bobSpace) = await SeedOwner("animated-sheet-b");
        var aliceBot = await CreateBot(alice, aliceSpace);
        var bobBot = await CreateBot(bob, bobSpace);
        var sheet = await UploadSheet(aliceSpace, aliceId, aliceBot.Id, Png(256, 128));

        var refused = await SetLegacyLook(bobSpace, bobId, bobBot.Id, AvatarChange(sheet, ValidSheet()));

        refused.Problem.Should().Contain("PNG picture of this space");
        (await Definition(bob, bobSpace, bobBot.Id)).Avatar.SheetFileId.Should().BeNull();
    }

    [Fact]
    public async Task A_real_named_person_is_refused_for_an_animated_look()
    {
        var (client, userId, spaceId) = await SeedOwner("animated-named-person");
        var bot = await CreateBot(client, spaceId);
        var picture = await Upload(client, spaceId, bot.Id, Png(96, 96));

        var refused = await OpenJob(
            spaceId, userId, bot.Id, new StartLookJobRequest("a realistic portrait of Ada Lovelace", null, picture.Id));

        refused.Problem.Should().Contain(
            "cannot generate a likeness of a real, named person");
        generator.Requests.Should().BeEmpty();
        (await Legacy(spaceId, userId, jobs => jobs.Find(bot.Id, Token))).Should().BeNull();
    }

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(model);
        services.AddSingleton<IModelImageGenerator>(generator);
        services.AddHostedService<Drover.Server.Bots.LookJobWorker>();
    }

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
        await using (var scope = Services.CreateAsyncScope())
        {
            var provider = scope.ServiceProvider;
            provider.GetRequiredService<TenantContext>().Set(spaceId, Guid.NewGuid());
            await using var work = await provider.GetRequiredService<TenantScope>().Begin(Token);
            string[] imageModels = [ImageModel, PlainModel];
            foreach (var imageModel in imageModels)
            {
                provider.GetRequiredService<DroverDbContext>().ModelCatalog.Add(
                    new ModelCatalogEntry
                    {
                        ModelConnectionId = connection.Id,
                        Model = imageModel,
                        DisplayName = imageModel,
                        Capabilities = new ModelCapabilities { ImageGeneration = true },
                    });
            }

            await work.Commit(Token);
        }

        return await Read<BotSummary>(
            await client.Post(
                $"{Space(spaceId)}/bots",
                new CreateBotRequest("Helper", "Answer briefly.", connection.Id, null)));
    }

    private async Task<long> Files(Guid spaceId, Guid botId)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, Guid.NewGuid());
        await using var work = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var count = await scope.ServiceProvider.GetRequiredService<DroverDbContext>()
            .Files.CountAsync(file => file.BotId == botId, Token);
        await work.Commit(Token);
        return count;
    }

    private Task<(LookJobBody? Job, string? Problem)> OpenJob(
        Guid spaceId, Guid userId, Guid botId, StartLookJobRequest request) =>
        Legacy(spaceId, userId, jobs => jobs.Start(botId, request, userId, Token));

    private async Task Start(Guid spaceId, Guid userId, Guid botId, StartLookJobRequest request)
    {
        var (job, problem) = await OpenJob(spaceId, userId, botId, request);
        job.Should().NotBeNull(problem);
    }

    private async Task<T> Legacy<T>(Guid spaceId, Guid userId, Func<LookJobService, Task<T>> run)
    {
        await using var scope = Services.CreateAsyncScope();
        var services = scope.ServiceProvider;
        services.GetRequiredService<TenantContext>().Set(spaceId, userId);
        return await run(services.GetRequiredService<LookJobService>());
    }

    // The worker makes the look on its own. The job is read until it is no longer being worked on.
    private async Task<LookJobBody> Finished(Guid spaceId, Guid userId, Guid botId)
    {
        for (var turn = 0; turn < 600; turn++)
        {
            var job = await Legacy(spaceId, userId, jobs => jobs.Find(botId, Token));
            if (job is not null && job.Status != LookJobStatuses.Working)
            {
                return job;
            }

            await Task.Delay(TimeSpan.FromMilliseconds(50), Token);
        }

        throw new TimeoutException("The look job was still being worked on.");
    }

    private static async Task<bool> Cutout(ApiClient client, Guid spaceId, Guid fileId)
    {
        var bytes = await (await client.Get($"{Space(spaceId)}/files/{fileId}")).Content.ReadAsByteArrayAsync(Token);
        using var picture = SKBitmap.Decode(bytes);
        return picture.GetPixel(0, 0).Alpha == 0 && picture.GetPixel(picture.Width / 2, picture.Height / 2).Alpha == 255;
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

    private async Task<Guid> UploadSheet(Guid spaceId, Guid userId, Guid botId, byte[] bytes)
    {
        await using var scope = Services.CreateAsyncScope();
        var services = scope.ServiceProvider;
        services.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var content = new MemoryStream(bytes);
        var upload = await services.GetRequiredService<BotAvatarService>().UploadSheet(botId, content, spaceId, userId, Token);
        return upload.File!.Id;
    }

    private async Task<BotChange> SetLegacyLook(Guid spaceId, Guid userId, Guid botId, UpdateBotRequest update)
    {
        await using var scope = Services.CreateAsyncScope();
        var services = scope.ServiceProvider;
        services.GetRequiredService<TenantContext>().Set(spaceId, userId);
        var bots = services.GetRequiredService<BotService>();
        await using var work = await services.GetRequiredService<TenantScope>().Begin(Token);
        var bot = await bots.FindBotView(botId, Token);
        var change = await bots.Update(botId, update.ToEdit(bot!), AuditActor.Person(userId), Token);
        await work.Commit(Token);
        return change;
    }

    private static async Task<BotDetail> Definition(ApiClient client, Guid spaceId, Guid botId) =>
        await Read<BotDetail>(await client.Get($"{Space(spaceId)}/bots/{botId}/definition"));

    private static UpdateBotRequest AvatarChange(Guid? sheetId, SpriteSheetBody? sheet) =>
        new(
            null,
            null,
            new BotAvatarBody(null, null, sheetId, sheet),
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

    private static SpriteSheetBody ValidSheet()
    {
        Dictionary<string, IReadOnlyList<SpriteFrameBody>> states = new()
        {
            [BotLookStates.Rest] = [new SpriteFrameBody(0, 500)],
            [BotLookStates.Thinking] = [new SpriteFrameBody(1, 200)],
            [BotLookStates.Writing] = [new SpriteFrameBody(2, 200)],
            [BotLookStates.Tool] = [new SpriteFrameBody(3, 160)],
            [BotLookStates.Waiting] = [new SpriteFrameBody(4, 400)],
            [BotLookStates.Idle] = [new SpriteFrameBody(5, 800)],
            [BotLookStates.Failed] = [new SpriteFrameBody(6, 300)],
        };
        return new SpriteSheetBody(64, 64, states);
    }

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

    // Stands in for an image model: it draws the nine poses of one made-up figure on the colour the prompt names,
    // or, when told to, scenery that no pose can be cut out of.
    private sealed class AnimatedImageGenerator : IModelImageGenerator
    {
        #region Properties

        public string Kind => ScriptedModelProvider.ConnectionKind;

        public Uri FixedAddress { get; } = new("https://images.example.test");

        public bool DrawsScenery { get; set; }

        public ConcurrentQueue<ModelImageRequest> Asked { get; } = new();

        public IReadOnlyList<ModelImageRequest> Requests => [.. Asked];

        #endregion

        #region Interface Implementations

        public bool KeepsReference(string model) => model == ImageModel;

        public Task<ModelImageResult> Generate(
            ModelEndpoint connection,
            string? apiKey,
            ModelImageRequest request,
            CancellationToken cancellationToken)
        {
            Asked.Enqueue(request);
            return Task.FromResult(
                new ModelImageResult(DrawsScenery ? Scenery() : Poses(Key(request.Prompt)), "image/png", request.Model)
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

        #region Private Methods

        private static SKColor Key(string prompt)
        {
            var at = prompt.IndexOf("(#", StringComparison.Ordinal);
            return at < 0 ? SKColors.Magenta : SKColor.Parse(prompt[(at + 1)..(at + 8)]);
        }

        private static byte[] Poses(SKColor key)
        {
            const float Cell = 256;
            using var bitmap = new SKBitmap(768, 768, SKColorType.Bgra8888, SKAlphaType.Premul);
            using (var canvas = new SKCanvas(bitmap))
            {
                canvas.Clear(key);
                using var clothes = new SKPaint { Color = new SKColor(40, 60, 110) };
                using var face = new SKPaint { Color = new SKColor(224, 172, 140), IsAntialias = true };
                using var mouth = new SKPaint { Color = SKColors.DarkRed };
                for (var pose = 0; pose < 9; pose++)
                {
                    var left = pose % 3 * Cell;
                    var top = pose / 3 * Cell;
                    canvas.Save();
                    canvas.ClipRect(SKRect.Create(left, top, Cell, Cell));
                    canvas.DrawRect(new SKRect(left + 50, top + 150, left + 206, top + Cell), clothes);
                    canvas.DrawCircle(left + 128, top + 100, 56, face);
                    canvas.DrawRect(new SKRect(left + 104, top + 120, left + 152, top + 124 + (pose * 2)), mouth);
                    canvas.Restore();
                }

                canvas.Flush();
            }

            return Encode(bitmap);
        }

        private static byte[] Scenery()
        {
            using var bitmap = new SKBitmap(768, 768, SKColorType.Bgra8888, SKAlphaType.Premul);
            using (var canvas = new SKCanvas(bitmap))
            {
                for (var band = 0; band < 24; band++)
                {
                    using var paint = new SKPaint { Color = new SKColor((byte)(band * 10), (byte)(240 - (band * 9)), (byte)(band % 2 * 200)) };
                    canvas.DrawRect(new SKRect(band * 32, 0, (band + 1) * 32, 768), paint);
                }

                canvas.Flush();
            }

            return Encode(bitmap);
        }

        private static byte[] Encode(SKBitmap bitmap)
        {
            using var image = SKImage.FromBitmap(bitmap);
            using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
            return encoded.ToArray();
        }

        #endregion
    }

    #endregion
}
