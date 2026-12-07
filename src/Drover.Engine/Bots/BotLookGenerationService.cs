namespace Drover.Engine.Bots;

/// <summary>Draws pictures for a bot's look through the space's image models, without storing any of them.</summary>
public sealed class BotLookGenerationService(
    TenantScope scope,
    TenantContext tenant,
    BotRepository bots,
    ImageModelLookup images,
    ModelConnectionCredentialRepository signIns,
    ISecretVault vault,
    ModelCredentials credentials,
    PolicyService policies,
    IOptions<DeploymentPolicyOptions> deployment,
    RunRepository runs,
    ILogger<BotLookGenerationService> logger)
{
    #region Constants

    internal const int MaxDescriptionCharacters = 1500;

    private const string Size = "1024x1024";

    private const string BackgroundKept = "The background could not be removed, so the picture keeps it.";

    #endregion

    #region Public Methods

    public async Task<BotLookOffer?> GetOffer(Guid botId, CancellationToken cancellationToken)
    {
        if (deployment.Value.Rules.AllowImageGeneration)
        {
            await images.RefreshMissingModels(botId, cancellationToken);
        }

        await using var work = await scope.Begin(cancellationToken);
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var maximum = await policies.GetMaxGeneratedLookOptions(
            tenant.SpaceId ?? throw new InvalidOperationException("Bot look generation needs a space."),
            cancellationToken);
        var choices = deployment.Value.Rules.AllowImageGeneration
            ? await images.List(bot.ModelConnectionId, cancellationToken)
            : [];
        await work.Commit(cancellationToken);
        return new BotLookOffer(
            deployment.Value.Rules.AllowImageGeneration,
            choices.Count > 0,
            maximum,
            deployment.Value.Rules.MaxFileBytes)
        {
            ImageModels = [.. choices.Select(ToModel)],
            Providers = deployment.Value.Rules.AllowImageGeneration ? images.ListProviders() : [],
        };
    }

    public async Task<(GeneratedBotLookOptions? Result, string? Problem)> Generate(
        Guid botId,
        GenerateBotLookRequest request,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowImageGeneration)
        {
            return (null, "This server does not allow generating pictures.");
        }

        var description = request.Description.Trim();
        if (description.Length is 0 or > MaxDescriptionCharacters)
        {
            return (null, $"Write a description of up to {MaxDescriptionCharacters} characters.");
        }

        if (RealPersonLook.Refuses(description))
        {
            return (
                null,
                string.Join(
                    ' ',
                    [
                        "DroverHand cannot generate a likeness of a real, named person.",
                        "Describe a made-up person or character.",
                    ]));
        }

        await images.RefreshMissingModels(botId, cancellationToken);
        var prepared = await Prepare(botId, request, cancellationToken);
        if (prepared.Problem is { } problem)
        {
            return (null, problem);
        }

        var ready = await credentials.Ready(prepared.Credential!, cancellationToken);
        if (ready.Problem is not null)
        {
            return (null, $"The image could not be generated. {ready.Message}");
        }

        var nativeTransparency = request.TransparentBackground is true
            && prepared.Generator!.SupportsTransparentBackground(prepared.Model!);
        var key = request.TransparentBackground is false || nativeTransparency ? null : KeyColour.For(description);
        var prompt = LookPrompts.Picture(description, key, nativeTransparency);
        List<GeneratedBotLookOption> options = [];
        for (var number = 1; number <= request.Count; number++)
        {
            var (generated, failure) = await GenerateOnce(
                prepared,
                ready,
                prompt,
                Size,
                null,
                userId,
                cancellationToken,
                nativeTransparency);
            if (failure is not null)
            {
                return (null, $"DroverHand could not generate options. {failure}");
            }

            var (clean, backgroundKept) = CleanPicture(generated!.Data, key, nativeTransparency);
            if (clean.Bytes is not { } bytes)
            {
                return (null, $"DroverHand could not generate options. {clean.Refusal}");
            }

            options.Add(
                new GeneratedBotLookOption(
                    $"Option {number} of {request.Count}",
                    "image/png",
                    Convert.ToBase64String(bytes))
                {
                    Note = request.TransparentBackground is true && backgroundKept ? BackgroundKept : null,
                });
        }

        return (new GeneratedBotLookOptions(options), null);
    }

    /// <summary>The image model a look would be drawn with: the one named, or the automatic choice.</summary>
    public async Task<(BotLookModel? Model, string? Problem)> FindModel(
        Guid botId,
        Guid? connectionId,
        string? model,
        CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowImageGeneration)
        {
            return (null, "This server does not allow generating pictures.");
        }

        await images.RefreshMissingModels(botId, cancellationToken);
        await using var work = await scope.Begin(cancellationToken);
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return (null, "Bot not found.");
        }

        var choices = await images.List(bot.ModelConnectionId, cancellationToken);
        await work.Commit(cancellationToken);
        var found = Choose(choices, connectionId, model);
        return found is null
            ? (null, choices.Count == 0
                ? "Generating a picture needs a model that makes images."
                : "Choose an available image model.")
            : (ToModel(found), null);
    }

    /// <summary>
    /// Draws one picture from a prompt this server wrote, with a reference picture where the model keeps one. Usage
    /// is recorded for the space like any generated picture.
    /// </summary>
    public async Task<(ModelImageResult? Picture, string? Problem)> Draw(
        Guid botId,
        string prompt,
        Guid userId,
        Guid? connectionId,
        string? model,
        ModelReferenceImage? reference,
        CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowImageGeneration)
        {
            return (null, "This server does not allow generating pictures.");
        }

        var prepared = await Prepare(
            botId,
            new GenerateBotLookRequest(string.Empty, 1)
            {
                ConnectionId = connectionId,
                Model = model,
            },
            cancellationToken);
        if (prepared.Problem is { } problem)
        {
            return (null, problem);
        }

        var ready = await credentials.Ready(prepared.Credential!, cancellationToken);
        if (ready.Problem is not null)
        {
            return (null, $"The image could not be generated. {ready.Message}");
        }

        return await GenerateOnce(prepared, ready, prompt, Size, reference, userId, cancellationToken);
    }

    #endregion

    #region Private Methods

    private (AvatarImageResult Image, bool BackgroundKept) CleanPicture(
        ReadOnlyMemory<byte> source, KeyColour? key, bool nativeTransparency)
    {
        var maxBytes = deployment.Value.Rules.MaxFileBytes;
        if (key is not null)
        {
            var (bytes, check) = LookPictures.CutOut(source, key);
            if (bytes is not null)
            {
                var cutout = LookPictures.Clean(bytes, maxBytes);
                if (cutout.Bytes is not null)
                {
                    return (cutout, false);
                }

                check = check with { FailedCheck = "cutout could not be prepared" };
            }

            logger.LogWarning(
                "Bot picture cutout failed at {FailedCheck}. Border median {BorderMedian}, match share {BorderShare}",
                check.FailedCheck,
                check.BorderMedian?.ToString(),
                check.BorderShare);
            return (LookPictures.Clean(source, maxBytes), true);
        }

        var original = LookPictures.Clean(source, maxBytes);
        var backgroundKept = nativeTransparency && original.Bytes is { } png && !LookPictures.HasTransparency(png);
        if (backgroundKept)
        {
            logger.LogWarning("The image provider returned an opaque bot picture after transparency was requested");
        }

        return (original, backgroundKept);
    }


    private async Task<(ModelImageResult? Generated, string? Problem)> GenerateOnce(
        Prepared prepared,
        ModelCredential ready,
        string prompt,
        string size,
        ModelReferenceImage? reference,
        Guid userId,
        CancellationToken cancellationToken,
        bool nativeTransparency = false)
    {
        ModelImageResult generated;
        try
        {
            using var outbound = OutboundAttempt.Begin(prepared.Policy!);
            generated = await prepared.Generator!.Generate(
                ready.For(
                    new ModelEndpoint(prepared.Connection!.Kind, prepared.Address!)
                    {
                        Limits = new DiscoveryLimits(
                            deployment.Value.Rules.MaxModelListBytes,
                            deployment.Value.Rules.MaxModelsPerConnection),
                    }),
                ready.Value,
                new ModelImageRequest(
                    prompt,
                    prepared.Model!,
                    size,
                    deployment.Value.Rules.MaxFileBytes)
                {
                    Reference = prepared.Generator.KeepsReference(prepared.Model!) ? reference : null,
                    TransparentBackground = nativeTransparency,
                },
                cancellationToken);
        }
        catch (ModelProviderException failure)
        {
            logger.LogWarning(
                "Generating a bot look picture failed through connection {ConnectionId}: {Failure}",
                prepared.Connection!.Id,
                failure.Failure);
            return (null, failure.Message);
        }

        await RecordUsage(prepared, generated, userId, cancellationToken);
        return (generated, null);
    }

    private async Task<Prepared> Prepare(
        Guid botId,
        GenerateBotLookRequest request,
        CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return new Prepared("Bot not found.");
        }

        var spaceId = tenant.SpaceId ?? throw new InvalidOperationException("Bot look generation needs a space.");
        var maximum = await policies.GetMaxGeneratedLookOptions(spaceId, cancellationToken);
        if (request.Count <= 0)
        {
            return new Prepared("Generate at least one option.");
        }

        if (request.Count > maximum)
        {
            return new Prepared($"This server allows at most {Count(maximum)} in one request.");
        }

        var choices = await images.List(bot.ModelConnectionId, cancellationToken);
        var found = Choose(choices, request.ConnectionId, request.Model);
        if (found is null)
        {
            return new Prepared(choices.Count == 0
                ? "Generating a picture needs a model that makes images."
                : "Choose an available image model.");
        }

        var credential = await credentials.Read(tenant, signIns, vault, found.Connection, cancellationToken);
        var policy = await policies.GetEffective(spaceId, cancellationToken);
        var imageAddress = found.Generator.FixedAddress
            ?? (Uri.TryCreate(found.Connection.BaseUrl, UriKind.Absolute, out var address) ? address : null);
        if (imageAddress is null)
        {
            return new Prepared("The bot's image model connection has no usable address.");
        }

        await work.Commit(cancellationToken);
        return new Prepared
        {
            BotId = botId,
            Connection = found.Connection,
            Model = found.Entry.Model,
            Pricing = found.Entry.EffectivePricing,
            Credential = credential,
            Policy = policy,
            Generator = found.Generator,
            Address = imageAddress,
        };
    }

    private async Task RecordUsage(
        Prepared prepared,
        ModelImageResult generated,
        Guid userId,
        CancellationToken cancellationToken)
    {
        var usage = RunGovernor.NonNegative(
            new ToolModelUsage(
                prepared.Connection!.Id,
                generated.Model,
                prepared.Pricing! with { Currency = generated.Usage.Currency },
                generated.Usage.InputTokens,
                generated.Usage.OutputTokens)
            {
                DirectCost = generated.Usage.Cost,
                HasTokenUsage = generated.Usage is { InputTokens: > 0 } or { OutputTokens: > 0 },
            });
        await using var work = await scope.Begin(cancellationToken);
        runs.Add(
            new UsageRecord
            {
                BotId = prepared.BotId,
                PrincipalUserId = userId,
                ModelConnectionId = usage.ModelConnectionId,
                Model = usage.Model,
                InputTokens = usage.InputTokens,
                OutputTokens = usage.OutputTokens,
                Cost = RunGovernor.Cost(usage),
                Currency = usage.Pricing.Currency,
            });
        await work.Commit(cancellationToken);
    }

    private static ImageModelChoice? Choose(IReadOnlyList<ImageModelChoice> choices, Guid? connectionId, string? model) =>
        connectionId is null && model is null
            ? (choices.Count > 0 ? choices[0] : null)
            : choices.FirstOrDefault(choice => choice.Connection.Id == connectionId && choice.Entry.Model == model);

    private static BotLookModel ToModel(ImageModelChoice choice) =>
        new(choice.Connection.Id, choice.Entry.Model, choice.Entry.DisplayName, choice.Connection.Name)
        {
            KeepsPicture = choice.Generator.KeepsReference(choice.Entry.Model),
        };

    private static string Count(int maximum) =>
        maximum == 1 ? "1 generated picture" : $"{maximum} generated pictures";

    #endregion

    #region Nested Types

    private sealed record Prepared(string? Problem = null)
    {
        public Guid BotId { get; init; }

        public ModelConnection? Connection { get; init; }

        public string? Model { get; init; }

        public ModelPricing? Pricing { get; init; }

        public ModelCredential? Credential { get; init; }

        public EffectivePolicy? Policy { get; init; }

        public IModelImageGenerator? Generator { get; init; }

        public Uri? Address { get; init; }
    }

    #endregion
}

/// <summary>A narrow refusal for a real person's requested likeness.</summary>
internal static class RealPersonLook
{
    #region Private Fields

    private static readonly string[] personWords =
        ["person", "people", "portrait", "likeness", "face", "man", "woman", "actor", "singer", "leader"];

    #endregion

    #region Public Methods

    public static bool Refuses(string description)
    {
        var words = description.Split(
            [' ', '\t', '\r', '\n', ',', '.', ':', ';', '-', '(', ')'],
            StringSplitOptions.RemoveEmptyEntries);
        var asksForPerson = personWords.Any(word => description.Contains(word, StringComparison.OrdinalIgnoreCase))
            || description.Contains("picture of ", StringComparison.OrdinalIgnoreCase)
            || description.Contains("image of ", StringComparison.OrdinalIgnoreCase);
        return asksForPerson && HasAdjacentCapitalizedWords(words);
    }

    #endregion

    #region Private Methods

    private static bool IsCapitalizedName(string word) =>
        word.Length > 1
        && char.IsUpper(word[0])
        && word.Skip(1).All(char.IsLetter);

    private static bool HasAdjacentCapitalizedWords(IEnumerable<string> words)
    {
        var previous = false;
        foreach (var word in words)
        {
            var capitalized = IsCapitalizedName(word);
            if (previous && capitalized)
            {
                return true;
            }

            previous = capitalized;
        }

        return false;
    }

    #endregion
}
