namespace Drover.Engine.Tests.Initiative;

/// <summary>
/// What a planning pass may do by the person's level, decided in code from the tool's sensitivity and never from words
/// in a prompt. The gate only narrows the bot's grants.
/// </summary>
public sealed class InitiativeGateTests
{
    #region Private Fields

    private static readonly InitiativeSource[] allSources = [InitiativeSource.Conversations, InitiativeSource.Notes, InitiativeSource.ToolReads];

    #endregion

    #region Offered

    [Theory]
    [InlineData(InitiativeLevel.Suggest, true, false, false)]
    [InlineData(InitiativeLevel.Draft, true, true, true)]
    [InlineData(InitiativeLevel.Act, true, true, true)]
    public void A_level_offers_read_tools_and_changing_tools_as_it_allows(
        InitiativeLevel level,
        bool offersRead,
        bool offersWrite,
        bool offersSend)
    {
        var gate = new InitiativeGate(level, allSources, UntrustedAction.Ask);

        gate.Offers(Tool("test.read", ToolSensitivity.Read)).Should().Be(offersRead);
        gate.Offers(Tool("test.write", ToolSensitivity.Write)).Should().Be(offersWrite);
        gate.Offers(Tool("mail.send", ToolSensitivity.Write)).Should().Be(offersSend);
    }

    [Theory]
    [InlineData(InitiativeLevel.Suggest)]
    [InlineData(InitiativeLevel.Draft)]
    [InlineData(InitiativeLevel.Act)]
    public void The_plan_tools_are_offered_at_every_level_and_whatever_the_person_lets_the_pass_read(InitiativeLevel level)
    {
        var gate = new InitiativeGate(level, [InitiativeSource.Conversations], UntrustedAction.Ask);

        PlanTools.Names.Should().OnlyContain(name => gate.Offers(Tool(name, ToolSensitivity.Write)));
    }

    [Fact]
    public void What_the_person_did_not_let_the_pass_read_is_not_offered()
    {
        var noTools = new InitiativeGate(InitiativeLevel.Act, [InitiativeSource.Conversations, InitiativeSource.Notes], UntrustedAction.Ask);
        var noNotes = new InitiativeGate(InitiativeLevel.Act, [InitiativeSource.Conversations, InitiativeSource.ToolReads], UntrustedAction.Ask);

        noTools.Offers(Tool("test.read", ToolSensitivity.Read)).Should().BeFalse();
        noTools.Offers(Tool(MemoryTools.Names[3], ToolSensitivity.Read)).Should().BeTrue();
        noNotes.Offers(Tool(MemoryTools.Names[3], ToolSensitivity.Read)).Should().BeFalse();
        noNotes.Offers(Tool(MemoryTools.Names[0], ToolSensitivity.Write)).Should().BeFalse();
        noNotes.Offers(Tool("test.read", ToolSensitivity.Read)).Should().BeTrue();
    }

    [Fact]
    public void Suggest_offers_no_memory_tool_that_changes_a_note()
    {
        var gate = new InitiativeGate(InitiativeLevel.Suggest, allSources, UntrustedAction.Ask);

        gate.Offers(Tool(MemoryTools.Names[3], ToolSensitivity.Read)).Should().BeTrue();
        gate.Offers(Tool(MemoryTools.Names[0], ToolSensitivity.Write)).Should().BeFalse();
        gate.Offers(Tool(MemoryTools.Names[2], ToolSensitivity.Write)).Should().BeFalse();
    }

    #endregion

    #region Effect

    [Theory]
    [InlineData(InitiativeLevel.Suggest, ToolSensitivity.Read, GrantEffect.Allow, false, GrantEffect.Allow)]
    [InlineData(InitiativeLevel.Suggest, ToolSensitivity.Write, GrantEffect.Allow, false, GrantEffect.Deny)]
    [InlineData(InitiativeLevel.Draft, ToolSensitivity.Read, GrantEffect.Allow, false, GrantEffect.Allow)]
    [InlineData(InitiativeLevel.Draft, ToolSensitivity.Write, GrantEffect.Allow, false, GrantEffect.Ask)]
    [InlineData(InitiativeLevel.Draft, ToolSensitivity.Write, GrantEffect.Ask, false, GrantEffect.Ask)]
    [InlineData(InitiativeLevel.Draft, ToolSensitivity.Write, GrantEffect.Deny, false, GrantEffect.Deny)]
    [InlineData(InitiativeLevel.Act, ToolSensitivity.Write, GrantEffect.Allow, false, GrantEffect.Allow)]
    [InlineData(InitiativeLevel.Act, ToolSensitivity.Write, GrantEffect.Ask, false, GrantEffect.Ask)]
    [InlineData(InitiativeLevel.Act, ToolSensitivity.Write, GrantEffect.Deny, false, GrantEffect.Deny)]
    [InlineData(InitiativeLevel.Act, ToolSensitivity.Write, GrantEffect.Allow, true, GrantEffect.Ask)]
    [InlineData(InitiativeLevel.Act, ToolSensitivity.Read, GrantEffect.Allow, true, GrantEffect.Allow)]
    public void The_effect_of_a_call_is_never_more_than_the_grant_and_follows_the_level(
        InitiativeLevel level,
        ToolSensitivity sensitivity,
        GrantEffect granted,
        bool tainted,
        GrantEffect expected)
    {
        var gate = new InitiativeGate(level, allSources, UntrustedAction.Ask);

        gate.EffectFor(Tool("test.tool", sensitivity), granted, tainted).Should().Be(expected);
    }

    [Fact]
    public void A_person_who_allows_it_lets_a_tainted_act_pass_use_its_grants()
    {
        var gate = new InitiativeGate(InitiativeLevel.Act, allSources, UntrustedAction.Allow);

        gate.EffectFor(Tool("mail.send", ToolSensitivity.Write), GrantEffect.Allow, tainted: true).Should().Be(GrantEffect.Allow);
        gate.EffectFor(Tool("mail.send", ToolSensitivity.Write), GrantEffect.Ask, tainted: true).Should().Be(GrantEffect.Ask, "allow never turns an ask into an allow");
    }

    [Fact]
    public void A_tool_that_is_not_offered_is_denied_whatever_it_was_granted()
    {
        var gate = new InitiativeGate(InitiativeLevel.Suggest, allSources, UntrustedAction.Allow);

        gate.EffectFor(Tool("mail.send", ToolSensitivity.Write), GrantEffect.Allow, tainted: false).Should().Be(GrantEffect.Deny);
    }

    #endregion

    #region May Ask Later

    [Theory]
    [InlineData(InitiativeLevel.Act, UntrustedAction.Ask, ToolSensitivity.Write, true)]
    [InlineData(InitiativeLevel.Act, UntrustedAction.Ask, ToolSensitivity.Read, false)]
    [InlineData(InitiativeLevel.Act, UntrustedAction.Allow, ToolSensitivity.Write, false)]
    [InlineData(InitiativeLevel.Draft, UntrustedAction.Ask, ToolSensitivity.Write, false)]
    [InlineData(InitiativeLevel.Suggest, UntrustedAction.Ask, ToolSensitivity.Write, false)]
    public void Only_a_changing_tool_of_an_act_pass_that_asks_after_untrusted_text_may_be_held_later(
        InitiativeLevel level,
        UntrustedAction afterUntrusted,
        ToolSensitivity sensitivity,
        bool expected)
    {
        var gate = new InitiativeGate(level, allSources, afterUntrusted);

        gate.MayAskLater(Tool("mail.send", sensitivity)).Should().Be(expected);
    }

    #endregion

    #region Test Data

    private static RunTool Tool(string name, ToolSensitivity sensitivity) =>
        new(
            new Tool
            {
                Name = name,
                DefinitionHash = "hash",
                SourceKind = ToolSourceKind.Builtin,
                Sensitivity = sensitivity,
            },
            GrantEffect.Allow,
            BuiltinTool.ModelName(name),
            null);

    #endregion
}
