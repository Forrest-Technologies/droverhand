namespace Drover.Engine.Tests.Rules;

/// <summary>
/// Runs the suggestion screening over the labeled sample set in <see cref="RuleSuggestionSample"/> against a real
/// decision model, and reports how many of the samples that are not rules were offered as one, and by name. This is
/// the number the owner reads before the setting ships on by default; this test does not fail on it.
/// The test is explicit and carries the Live trait: the normal run, and pull request CI, never execute it. Set the
/// decision model to use, per kind, DROVER_TEST_DECISION_TYPESAFE_KEY and DROVER_TEST_DECISION_TYPESAFE_MODEL (or
/// CLOUDFLARE_WORKERS_AI with DROVER_TEST_DECISION_CLOUDFLARE_WORKERS_AI_ADDRESS, OPENROUTER, MICROSOFT_FOUNDRY, or
/// SYSTEMONE_COMPATIBLE), then run:
/// <c>DROVER_TEST_DECISION_TYPESAFE_KEY=... DROVER_TEST_DECISION_TYPESAFE_MODEL=... dotnet test --project tests/Drover.Engine.Tests -- --explicit only --filter-class "*RuleSuggestionsLiveTests"</c>.
/// It makes one screening call per sample, 64 calls of a few hundred input tokens each.
/// </summary>
[Trait("Live", "true")]
public sealed class RuleSuggestionsLiveTests(PostgresServer postgres)
{
    #region Tests

    [Fact(Explicit = true)]
    public async Task Reports_how_many_of_the_non_rules_were_suggested()
    {
        var kind = Kind();
        var services = new ServiceCollection();
        services.AddSystemOneDecisionModels();
        await using var provider = services.BuildServiceProvider();
        var selected = provider.GetServices<IDecisionModelProvider>().Single(candidate => candidate.Kind == kind.Kind);
        var endpoint = new ModelEndpoint(kind.Kind, kind.FixedAddress ?? new Uri(Read(kind, "ADDRESS")));
        var key = kind.KeyRequired ? Read(kind, "KEY") : Environment.GetEnvironmentVariable(Variable(kind, "KEY"));
        var model = Read(kind, "MODEL");
        var client = selected.CreateClient(endpoint, key, model);

        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: replace =>
            replace.AddSingleton<FindDecisionModel>(_ => (_, _, _) => Task.FromResult<SpaceDecisionModel?>(new SpaceDecisionModel(client, model, null) { Pricing = new ModelPricing { InputPerMillion = 1.0m } })));

        var stored = new List<(RuleSuggestionSample Sample, RuleSuggestion Suggestion)>();
        var asked = 0;

        foreach (var sample in RuleSuggestionSample.All)
        {
            var thread = await world.NewThread();
            var (runId, messageId) = await SeedRunAndMessage(world, thread, sample.Text);
            await using var scope = host.Services.CreateAsyncScope();
            var screener = scope.ServiceProvider.GetRequiredService<RuleSuggestions>();
            await screener.Screen(new ScreenRequest(world.SpaceId, world.UserId, thread, messageId, runId, runId, world.BotId), TestContext.Current.CancellationToken);
            asked++;
            var found = await world.Read(db => db.RuleSuggestions.Where(suggestion => suggestion.MessageId == messageId).ToListAsync(TestContext.Current.CancellationToken));

            if (found.Count > 0)
            {
                stored.Add((sample, found[0]));
            }
        }

        var rules = RuleSuggestionSample.All.Where(sample => sample.StandingRule).ToList();
        var nonRules = RuleSuggestionSample.All.Where(sample => !sample.StandingRule).ToList();
        var picked = stored.Select(item => item.Sample).ToList();
        var caught = picked.Count(sample => sample.StandingRule);
        var falsePositives = picked.Where(sample => !sample.StandingRule).ToList();

        var falsePositiveList = falsePositives.Count > 0 ? $" ({string.Join(", ", falsePositives.Select(sample => sample.Label))})" : string.Empty;
        TestContext.Current.SendDiagnosticMessage(
            $"Screened {asked} labeled samples against {kind.DisplayName} ({model}). Standing rules caught: {caught}/{rules.Count}. Non-rules suggested: {falsePositives.Count}/{nonRules.Count}{falsePositiveList}.");

        caught.Should().BeGreaterThan(0, "the canary: at least the clearest standing rule is caught, or nothing works at all");
    }

    #endregion

    #region Private Methods

    private static async Task<(Guid RunId, Guid MessageId)> SeedRunAndMessage(RunWorld world, Guid threadId, string text) =>
        await world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var run = new Run
            {
                SpaceId = world.SpaceId,
                ThreadId = threadId,
                BotId = world.BotId,
                PrincipalUserId = world.UserId,
                Trigger = RunTrigger.Message,
                Depth = 0,
            };
            run.RootRunId = run.Id;
            db.Runs.Add(run);
            var message = new Message
            {
                SpaceId = world.SpaceId,
                AudienceUserId = world.UserId,
                ThreadId = threadId,
                Position = 1,
                Role = MessageRole.User,
                AuthorUserId = world.UserId,
                Parts = [new TextPart(text)],
                CreatedAt = DateTimeOffset.UtcNow,
            };
            db.Messages.Add(message);
            await db.SaveChangesAsync(RunWorld.Token);
            return (run.Id, message.Id);
        });

    private static SystemOneKind Kind() => (Environment.GetEnvironmentVariable("DROVER_TEST_DECISION_KIND") ?? "typesafe").ToLowerInvariant() switch
    {
        "typesafe" => SystemOneKinds.TypeSafe,
        "cloudflare_workers_ai" => SystemOneKinds.CloudflareWorkersAi,
        "openrouter" => SystemOneKinds.OpenRouter,
        "microsoft_foundry" => SystemOneKinds.MicrosoftFoundry,
        "systemone_compatible" => SystemOneKinds.Compatible,
        var other => throw new InvalidOperationException($"DROVER_TEST_DECISION_KIND is not a kind this test knows: {other}"),
    };

    private static string Variable(SystemOneKind kind, string part) => $"DROVER_TEST_DECISION_{kind.Kind.ToUpperInvariant()}_{part}";

    private static string Read(SystemOneKind kind, string part) =>
        Environment.GetEnvironmentVariable(Variable(kind, part))
        ?? throw new InvalidOperationException($"Set {Variable(kind, part)} to run the live test of {kind.DisplayName}.");

    #endregion
}
