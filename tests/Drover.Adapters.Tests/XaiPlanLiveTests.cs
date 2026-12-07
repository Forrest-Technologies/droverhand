namespace Drover.Adapters.Tests;

/// <summary>
/// Signs in to the real xAI plan once, as the owner, with the device-code flow, then lists models at the inference
/// address. Whether a plan token is accepted there is unconfirmed: this test is how the owner settles it. It carries
/// the Live trait and is explicit, so the normal run and pull request CI never execute it. Run it with:
/// <c>dotnet test --project tests/Drover.Adapters.Tests -- --explicit only --filter-class "*XaiPlanLiveTests"</c>.
/// A model name is read from DROVER_TEST_XAI_MODEL; without it the test stops after the model list.
/// </summary>
[Trait("Live", "true")]
public sealed class XaiPlanLiveTests
{
    #region Private Fields

    private const string ModelVariable = "DROVER_TEST_XAI_MODEL";

    #endregion

    #region Sign-In

    [Fact(Explicit = true)]
    public async Task The_owner_approves_a_device_code_and_the_plan_token_lists_models()
    {
        var cancellation = TestContext.Current.CancellationToken;
        var settings = new ChangingOptions<XaiPlanOptions>(new XaiPlanOptions());
        var clients = new ServiceCollection().AddHttpClient().BuildServiceProvider().GetRequiredService<IHttpClientFactory>();
        var signIn = new XaiPlanSignIn(clients, settings, TimeProvider.System);
        var provider = new XaiPlanProvider(clients, settings);
        var attempt = new ModelSignInAttempt(
            Guid.NewGuid(),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(16)),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(32)),
            Convert.ToHexString(RandomNumberGenerator.GetBytes(16)),
            null);

        var step = await signIn.Begin(attempt, cancellation);
        TestContext.Current.SendDiagnosticMessage($"Open this address and approve. Code: {step.Code}. Address: {step.Address}");
        var begun = attempt with { Begun = step.Kept };
        var deadline = TimeProvider.System.GetUtcNow() + TimeSpan.FromMinutes(5);
        ModelTokens? tokens = null;

        while (TimeProvider.System.GetUtcNow() < deadline)
        {
            cancellation.ThrowIfCancellationRequested();

            try
            {
                tokens = await signIn.Finish(begun, new ModelSignInReturn(string.Empty), cancellation);
            }
            // A slower poll is the provider's instruction. The loop waits that long and asks again.
#pragma warning disable DRV0005
            catch (ModelSignInSlowDownException slow)
            {
                await Task.Delay(slow.Interval ?? TimeSpan.FromSeconds(5), cancellation);
                continue;
            }
#pragma warning restore DRV0005

            if (tokens is not null)
            {
                break;
            }

            await Task.Delay(step.Interval ?? TimeSpan.FromSeconds(5), cancellation);
        }

        tokens.Should().NotBeNull("the owner approved the device code before the wait ended");
        var connection = new ModelEndpoint(XaiPlanProvider.ConnectionKind, settings.CurrentValue.ApiAddress);
        (await provider.ListModels(connection, tokens!.AccessToken, cancellation)).Should().NotBeEmpty();

        if (Environment.GetEnvironmentVariable(ModelVariable) is { Length: > 0 } model)
        {
            var reply = await provider.CreateChatClient(connection, tokens.AccessToken, model, new ModelSettings()).Ask("Say hello.");
            reply.Text.Should().NotBeNullOrWhiteSpace();
        }
    }

    #endregion
}
