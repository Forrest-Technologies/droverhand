namespace Drover.Engine.Tests.Tools;

/// <summary>
/// A card larger than a tool result's usual preview reaches the live conversation whole, so the client draws the
/// card instead of falling back to its plain text.
/// </summary>
public sealed class ConversationCardPreviewTests(PostgresServer postgres)
{
    #region Public Methods

    [Fact]
    public async Task A_card_larger_than_500_characters_reaches_the_live_event_whole()
    {
        var choices = Enumerable.Range(1, 8).Select(index => $"{index} {new string('x', 90)}").ToArray();
        var card = JsonSerializer.Serialize(new { kind = CardKinds.Choices, title = "Long card", choices });
        card.Length.Should().BeGreaterThan(500);

        var script = new ScriptedModel(
            [new ToolCallOutput("card", BuiltinTool.ModelName(ConversationCards.ShowName), card)],
            [new TextOutput("Choose one.")]);
        await using var world = await RunWorld.Create(postgres, script);
        world.StartHost();

        var runId = await world.Post(await world.NewThread(), "Show a long card.");
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        var completed = RunWorld.Data<ToolCompleted>(
            (await world.ReadEvents(runId)).Single(stored => stored.Type == RunEventTypes.ToolCompleted));

        completed.Preview.Length.Should().BeGreaterThan(500, "a card is not cut at the preview length");
        JsonSerializer.Deserialize<CardSpec>(completed.Preview).Should().BeOfType<ChoicesSpec>()
            .Which.Choices.Should().HaveCount(8);
    }

    #endregion
}
