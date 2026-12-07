namespace Drover.Adapters.Conformance.Phone;

/// <summary>Which connection the rig hands out: one the provider accepts, or one it refuses.</summary>
public enum PhoneCallerScenario
{
    ValidKey,
    InvalidKey,
}

/// <summary>
/// A caller wired to its provider for one scenario, the key it was given, and how many calls that provider has had
/// placed through it. <see cref="CallsPlaced"/> counts only calls that passed every check and reached the provider.
/// </summary>
public sealed record PhoneCallerRig(
    IPhoneCallerProvider Provider,
    IPhoneCaller Caller,
    string ApiKey,
    Func<int> CallsPlaced);

/// <summary>
/// What every phone-calling adapter must do, whatever its wire: place a call, read it back with its summary and
/// speaker-attributed transcript, refuse a key it does not know without leaking it, refuse a number no adapter may
/// dial, and stay honest about cancellation. No test in this suite places a real call: the rig answers offline.
/// </summary>
public abstract class PhoneCallerConformance
{
    #region Adapter Hooks

    /// <summary>A caller whose provider answers for the given scenario, offline.</summary>
    protected abstract PhoneCallerRig Rig(PhoneCallerScenario scenario);

    #endregion

    #region Adapter Fixtures

    private static CancellationToken Token => TestContext.Current.CancellationToken;

    #endregion

    #region Placing a call

    [Fact]
    public async Task Place_call_returns_call_id_and_get_call_returns_status_summary_and_transcript()
    {
        var rig = Rig(PhoneCallerScenario.ValidKey);

        var request = new PlacePhoneCallRequest("+14155552671", "Confirm the appointment.");
        var placed = await rig.Caller.PlaceCall(request, Token);

        placed.CallId.Should().NotBeNullOrWhiteSpace();
        Enum.IsDefined(placed.Status).Should().BeTrue();

        var details = await rig.Caller.GetCall(placed.CallId, Token);

        details.CallId.Should().Be(placed.CallId);
        Enum.IsDefined(details.Status).Should().BeTrue();
        details.Summary.Should().NotBeNullOrWhiteSpace();
        details.Transcript.Should().NotBeEmpty();
        details.Transcript.Should().OnlyContain(turn =>
            !string.IsNullOrWhiteSpace(turn.Speaker) && !string.IsNullOrWhiteSpace(turn.Text));
        rig.CallsPlaced().Should().Be(1);
    }

    [Fact]
    public async Task Test_connection_validates_key_without_placing_a_call()
    {
        var valid = Rig(PhoneCallerScenario.ValidKey);
        var accepted = await valid.Provider.TestConnection(valid.ApiKey, Token);

        accepted.Succeeded.Should().BeTrue();

        var invalid = Rig(PhoneCallerScenario.InvalidKey);
        var refused = await invalid.Provider.TestConnection(invalid.ApiKey, Token);

        refused.Succeeded.Should().BeFalse();
        refused.Failure.Should().Be(ModelFailure.InvalidKey);
        refused.Message.Should().NotContain(invalid.ApiKey);
        valid.CallsPlaced().Should().Be(0);
        invalid.CallsPlaced().Should().Be(0);
    }

    #endregion

    #region Refusals

    [Fact]
    public async Task Invalid_key_throws_invalid_key_without_leaking_secret()
    {
        var rig = Rig(PhoneCallerScenario.InvalidKey);

        var call = async () =>
            await rig.Caller.PlaceCall(new PlacePhoneCallRequest("+14155552671", "Say hello."), Token);

        var thrown = (await call.Should().ThrowAsync<PhoneCallerException>()).Which;
        thrown.Failure.Should().Be(PhoneCallerFailure.InvalidKey);
        thrown.Message.Should().NotContain(rig.ApiKey);
        thrown.ToString().Should().NotContain(rig.ApiKey);
        rig.CallsPlaced().Should().Be(0);
    }

    [Fact]
    public async Task Unknown_call_id_throws_not_found()
    {
        var rig = Rig(PhoneCallerScenario.ValidKey);

        var call = async () => await rig.Caller.GetCall("call-that-does-not-exist", Token);

        (await call.Should().ThrowAsync<PhoneCallerException>()).Which.Failure.Should().Be(PhoneCallerFailure.NotFound);
    }

    [Theory]
    [InlineData("911")]
    [InlineData("112")]
    [InlineData("999")]
    [InlineData("000")]
    [InlineData("110")]
    [InlineData("+1911")]
    [InlineData("+49110")]
    [InlineData("+44112")]
    [InlineData("+61000")]
    [InlineData("+1 900 555 0100")]
    [InlineData("+44 900 123 4567")]
    [InlineData("+49 900 123 456")]
    [InlineData("+33 890 123 456")]
    [InlineData("+61 190 555 123")]
    [InlineData("0900 123 4567")]
    public async Task Emergency_and_premium_numbers_are_refused_before_any_call(string number)
    {
        var rig = Rig(PhoneCallerScenario.ValidKey);

        var call = async () => await rig.Caller.PlaceCall(new PlacePhoneCallRequest(number, "Say hello."), Token);

        (await call.Should().ThrowAsync<PhoneCallerException>()).Which.Failure.Should().Be(PhoneCallerFailure.Refused);
        rig.CallsPlaced().Should().Be(0);
    }

    [Theory]
    [InlineData("")]
    [InlineData("+")]
    [InlineData("not-a-number")]
    [InlineData("+0123456789")]
    [InlineData("+123456")]
    [InlineData("+1234567890123456")]
    [InlineData("14155552671")]
    [InlineData("+1-415-555-2671")]
    public async Task An_undialable_number_is_refused_before_any_call(string number)
    {
        var rig = Rig(PhoneCallerScenario.ValidKey);

        var call = async () => await rig.Caller.PlaceCall(new PlacePhoneCallRequest(number, "Say hello."), Token);

        var thrown = (await call.Should().ThrowAsync<PhoneCallerException>()).Which;
        thrown.Failure.Should().Be(PhoneCallerFailure.InvalidNumber);
        rig.CallsPlaced().Should().Be(0);
    }

    #endregion

    #region Cancellation

    [Fact]
    public async Task Cancellation_throws_and_places_no_call()
    {
        var rig = Rig(PhoneCallerScenario.ValidKey);
        using var cancelled = new CancellationTokenSource();
        await cancelled.CancelAsync();

        var call = async () =>
            await rig.Caller.PlaceCall(new PlacePhoneCallRequest("+14155552671", "Say hello."), cancelled.Token);

        await call.Should().ThrowAsync<OperationCanceledException>();
        rig.CallsPlaced().Should().Be(0);
    }

    #endregion
}
