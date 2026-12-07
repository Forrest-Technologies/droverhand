namespace Drover.Adapters.Tests;

[Trait("Live", "true")]
public sealed class HonchoLiveTests
{
    #region Public Methods

    [Fact(Explicit = true)]
    public async Task Learns_across_threads_and_forgets_on_a_real_honcho_server()
    {
        var url = Environment.GetEnvironmentVariable("DROVER_TEST_HONCHO_URL")
            ?? throw new InvalidOperationException("Set DROVER_TEST_HONCHO_URL to a Honcho test server.");
        var token = TestContext.Current.CancellationToken;
        var scope = new MemoryScope(Guid.CreateVersion7(), Guid.CreateVersion7(), Guid.CreateVersion7(), Guid.CreateVersion7());
        var otherThread = scope with { ThreadId = Guid.CreateVersion7() };
        var services = new ServiceCollection();
        services.AddHonchoMemory(options =>
        {
            options.BaseUrl = url;
            options.ApiKey = Environment.GetEnvironmentVariable("DROVER_TEST_HONCHO_KEY");
        });

        await using var serviceProvider = services.BuildServiceProvider();
        var provider = serviceProvider.GetRequiredService<IMemoryProvider>();
        var person = new MemoryPersonScope(scope.SpaceId, scope.PersonId);

        try
        {
            await provider.Remember(scope,
                [new MemoryTurn(MemorySpeaker.Person, "My favorite tea is oolong. Please remember it.", DateTimeOffset.UtcNow)],
                token);

            var request = new MemoryRecallRequest("What is my favorite tea?", 4000, [scope.ThreadId]);
            using var wait = CancellationTokenSource.CreateLinkedTokenSource(token);
            wait.CancelAfter(TimeSpan.FromMinutes(2));
            while (true)
            {
                var recall = await provider.Recall(otherThread, request, wait.Token);
                if (recall?.Summary?.Contains("oolong", StringComparison.OrdinalIgnoreCase) is true)
                {
                    break;
                }

                await Task.Delay(TimeSpan.FromSeconds(2), wait.Token);
            }

            await provider.ForgetConversation(scope, token);
            var forgotten = await provider.Recall(scope, request with { SourceThreadIds = null }, token);
            forgotten.Should().BeNull();
        }
        finally
        {
            using var cleanup = new CancellationTokenSource(TimeSpan.FromSeconds(30));
            await provider.ForgetPerson(person, cleanup.Token);
        }
    }

    #endregion
}
