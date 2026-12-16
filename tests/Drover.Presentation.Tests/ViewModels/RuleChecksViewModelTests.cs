namespace Drover.Presentation.Tests.ViewModels;

public sealed class RuleChecksViewModelTests : IDisposable
{
    #region Private Fields

    private static readonly string path = $"/api/spaces/{Samples.Session().Spaces[0].Id}/decision-model";

    private static readonly DecisionModelKindResponse[] kinds =
    [
        new("typesafe", "TypeSafe", "required", "fixed", "jev-latest"),
        new("cloudflare_workers_ai", "Cloudflare Workers AI", "required", "account", "clef-flash",
            ["clef-flash", "clef"], KeyLabel: "API token"),
        new("microsoft_foundry", "Microsoft Foundry", "required", "address", AddressLabel: "Resource address"),
        new("systemone_compatible", "Another server", "optional", "address"),
        new("model_without_key", "A keyless sample", "none", "fixed"),
    ];

    private static readonly DateTimeOffset checkedAt = new(2026, 11, 28, 12, 0, 0, TimeSpan.Zero);

    private readonly FakeServer server = new();

    #endregion

    #region Public Methods

    public void Dispose() => server.Dispose();

    [Fact]
    public async Task Only_the_chosen_providers_fields_are_shown()
    {
        var model = OpenModel();
        await model.Load();
        model.OpenConfiguration();

        model.Provider.Should().Be(kinds[0]);
        model.Model.Should().Be("jev-latest");
        model.KeyLabel.Should().Be("API key");
        model.ShowsAddress.Should().BeFalse();
        model.ShowsAccount.Should().BeFalse();
        model.Disclosure.Should().Contain("to TypeSafe").And.Contain("screen content");
        model.Key = SampleKey();

        model.ChooseProvider("cloudflare_workers_ai");

        model.Model.Should().Be("clef-flash");
        model.Key.Should().BeEmpty();
        model.KeyLabel.Should().Be("API token");
        model.ShowsAddress.Should().BeFalse();
        model.ShowsAccount.Should().BeTrue();
        model.ModelChoices.Should().Equal("clef-flash", "clef");
        model.Disclosure.Should().Contain("to Cloudflare Workers AI").And.Contain("screen content");
        model.Account = "test-account";

        model.ChooseProvider("microsoft_foundry");

        model.ShowsAddress.Should().BeTrue();
        model.ShowsAccount.Should().BeFalse();
        model.Account.Should().BeEmpty();
        model.AddressLabel.Should().Be("Resource address");
        model.Model.Should().BeEmpty();
        model.Address = "https://sample.test/";

        model.ChooseProvider("systemone_compatible");

        model.Address.Should().BeEmpty();
        model.KeyLabel.Should().Be("API key (optional)");
        model.ChooseProvider("model_without_key");
        model.KeyLabel.Should().BeNull();
    }

    [Fact]
    public async Task A_failed_test_keeps_the_fields_and_says_why()
    {
        const string Message = "The provider refused the key. Check the key and try again.";
        var model = OpenModel();
        server.Answer("PUT", path, Connection("pending"));
        var failed = Connection("failed") with { LastError = Message, TestedAt = checkedAt };
        server.Answer("POST", $"{path}/test", new DecisionModelTestResponse(false, "invalid_key", Message, failed));

        await model.Load();
        model.OpenConfiguration();
        var key = SampleKey();
        model.Key = key;
        await model.ConnectAndTest();

        model.Editing.Should().BeTrue();
        model.Key.Should().Be(key);
        model.Model.Should().Be("jev-latest");
        model.Problem.Should().Be(Message);
        model.Connection.Should().Be(failed);
        model.TestMessage.Should().BeNull();

        model.CloseConfiguration();

        model.Key.Should().BeEmpty();
        model.Connection!.LastError.Should().Be(Message);
    }

    [Fact]
    public async Task A_successful_test_uses_the_server_time_and_clears_the_key()
    {
        const string Message = "Connected. Answered in 37 ms.";
        var model = OpenModel();
        server.Answer("PUT", path, Connection("pending"));
        var ready = Connection("ready") with { TestedAt = checkedAt };
        server.Answer("POST", $"{path}/test", new DecisionModelTestResponse(true, null, Message, ready));
        await model.Load();
        model.OpenConfiguration();
        var key = SampleKey();
        model.Key = key;

        await model.ConnectAndTest();

        var request = JsonNode.Parse(server.Sent("PUT", path).Should().ContainSingle().Subject)!;
        request["kind"]!.GetValue<string>().Should().Be("typesafe");
        request["model"]!.GetValue<string>().Should().Be("jev-latest");
        request["apiKey"]!.GetValue<string>().Should().Be(key);
        request["address"].Should().BeNull();
        request["account"].Should().BeNull();
        server.Sent("POST", $"{path}/test").Should().ContainSingle();
        model.Editing.Should().BeFalse();
        model.Key.Should().BeEmpty();
        model.Connection.Should().Be(ready);
        model.TestMessage.Should().Be(Message);
    }

    [Fact]
    public async Task A_member_gets_no_changing_control()
    {
        var model = OpenModel("member", Connection("ready"));
        await model.Load();

        model.Connection.Should().NotBeNull();
        await AssertReadOnly(model);
    }

    [Fact]
    public async Task Fast_computer_use_can_connect_and_test_a_model_when_judged_rules_are_off()
    {
        var model = OpenModel(allowed: false);
        server.Answer("PUT", path, Connection("pending"));
        var ready = Connection("ready");
        server.Answer("POST", $"{path}/test", new DecisionModelTestResponse(true, null, "Connected.", ready));
        await model.Load();

        model.OpenConfiguration();
        model.Key = SampleKey();
        await model.ConnectAndTest();

        model.State!.JudgedRulesAllowed.Should().BeFalse();
        server.Sent("PUT", path).Should().ContainSingle();
        server.Sent("POST", $"{path}/test").Should().ContainSingle();
        model.Connection.Should().Be(ready);
        model.CanChangeFastComputerUse.Should().BeTrue();
    }

    [Fact]
    public async Task Fast_computer_use_is_one_space_setting_and_needs_a_ready_model_to_turn_on()
    {
        var model = OpenModel(connection: Connection("pending"));
        await model.Load();

        model.FastComputerUse.Should().BeFalse();
        model.CanChangeFastComputerUse.Should().BeFalse();
        await model.SetFastComputerUse(true);
        server.Sent("PUT", $"{path}/fast-computer-use").Should().BeEmpty();

        server.Answer("GET", path,
            new DecisionModelState(Connection("ready"), 0, kinds, true, FastComputerUseAllowed: true));
        await model.Load();
        server.Answer("PUT", $"{path}/fast-computer-use", new FastComputerUseSetting(true));

        await model.SetFastComputerUse(true);

        model.FastComputerUse.Should().BeTrue();
        var request = JsonNode.Parse(server.Sent("PUT", $"{path}/fast-computer-use").Should().ContainSingle().Subject)!;
        request["enabled"]!.GetValue<bool>().Should().BeTrue();
    }

    [Fact]
    public async Task Server_policy_blocks_enabling_but_an_existing_opt_in_can_be_turned_off()
    {
        var blocked = OpenModel(connection: Connection("ready"), pilotAllowed: false);
        await blocked.Load();

        blocked.CanChangeFastComputerUse.Should().BeFalse();
        await blocked.SetFastComputerUse(true);
        server.Sent("PUT", $"{path}/fast-computer-use").Should().BeEmpty();

        var enabled = OpenModel(connection: Connection("ready"), fastComputerUse: true, pilotAllowed: false);
        await enabled.Load();
        server.Answer("PUT", $"{path}/fast-computer-use", new FastComputerUseSetting(false));

        enabled.CanChangeFastComputerUse.Should().BeTrue();
        await enabled.SetFastComputerUse(false);
        enabled.FastComputerUse.Should().BeFalse();
    }

    [Fact]
    public async Task Disconnect_says_how_many_rules_stop()
    {
        var model = OpenModel(connection: Connection("ready"));
        await model.Load();
        server.Answer("GET", path,
            new DecisionModelState(Connection("ready"), 2, kinds, true, FastComputerUseAllowed: true));
        server.Answer("DELETE", path, HttpStatusCode.NoContent);

        await model.OpenDisconnect();

        model.ConfirmingDisconnect.Should().BeTrue();
        model.DisconnectWords.Should().Be("2 rules will stop being checked.");
        server.Sent("DELETE", path).Should().BeEmpty();

        model.CloseDisconnect();
        await model.Disconnect();
        server.Sent("DELETE", path).Should().BeEmpty();

        await model.OpenDisconnect();
        await model.Disconnect();
        server.Sent("DELETE", path).Should().ContainSingle();
        model.Connection.Should().BeNull();
        model.ConfirmingDisconnect.Should().BeFalse();
    }

    [Fact]
    public async Task Replacing_a_key_never_prefills_the_stored_value()
    {
        var model = OpenModel(connection: Connection("ready"));
        server.Answer("PUT", $"{path}/key", Connection("pending"));
        await model.Load();
        model.OpenReplacement();

        model.NewKey.Should().BeEmpty();
        var key = SampleKey();
        model.NewKey = key;
        await model.ReplaceKey();

        var request = JsonNode.Parse(server.Sent("PUT", $"{path}/key").Should().ContainSingle().Subject)!;
        request["apiKey"]!.GetValue<string>().Should().Be(key);
        model.Replacing.Should().BeFalse();
        model.NewKey.Should().BeEmpty();
        model.Connection!.Status.Should().Be("pending");
        server.Sent("POST", $"{path}/test").Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private RuleChecksViewModel OpenModel(
        string role = "owner",
        DecisionModelResponse? connection = null,
        bool allowed = true,
        bool fastComputerUse = false,
        bool pilotAllowed = true)
    {
        var api = server.CreateApi();
        var session = new SessionState(api, new ShareInbox());
        session.Begin(Samples.Session(role));
        server.Answer("GET", path, new DecisionModelState(connection, 0, kinds, allowed, fastComputerUse, pilotAllowed));
        return new(api, session, NullLogger<RuleChecksViewModel>.Instance);
    }

    private async Task AssertReadOnly(RuleChecksViewModel model)
    {
        model.CanEdit.Should().BeFalse();
        model.CanConfigure.Should().BeFalse();
        model.CanTest.Should().BeFalse();
        model.CanReplaceKey.Should().BeFalse();
        model.CanChangeFastComputerUse.Should().BeFalse();
        model.OpenConfiguration();
        model.OpenReplacement();
        await model.OpenDisconnect();
        await model.Test();
        await model.SetFastComputerUse(true);

        model.Editing.Should().BeFalse();
        model.Replacing.Should().BeFalse();
        model.ConfirmingDisconnect.Should().BeFalse();
        server.Requests.Should().ContainSingle().Which.Method.Should().Be("GET");
    }

    private static DecisionModelResponse Connection(string status) =>
        new("typesafe", "TypeSafe", null, null, "jev-latest", true, status, null, null, null);

    private static string SampleKey() => Guid.NewGuid().ToString("N");

    #endregion
}
