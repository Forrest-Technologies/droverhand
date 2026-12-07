namespace Drover.Data.Tests;

/// <summary>
/// The message table's two seeded shapes, a person's text message and a handoff note, so both keep their space and
/// audience coverage in the generated isolation checks.
/// </summary>
[Collection(PostgresFixtureDefinition.Name)]
public sealed class MessageIsolationTests(IsolationFixture isolation) : IClassFixture<IsolationFixture>
{
    #region Public Methods

    [Fact]
    public async Task Isolation_covers_person_text_messages_and_handoff_notes()
    {
        var harness = isolation.For("messages");
        var table = harness.Table("messages");
        var world = await harness.NewWorld();
        var own = await harness.Seed(table, RowPlacement.Shared(world.SpaceA, world.UserA1));
        var other = await harness.Seed(table, RowPlacement.Shared(world.SpaceB, world.UserB1));
        SeededRow[] ours = [own, .. own.More];
        SeededRow[] theirs = [other, .. other.More];

        ours.Should().HaveCount(2, "the seeder keeps the person's text message and adds the handoff note beside it");
        theirs.Should().HaveCount(2);

        await using var asA = await harness.Open(world.SpaceA, world.UserA1);
        await using var asB = await harness.Open(world.SpaceB, world.UserB1);

        foreach (var row in ours)
        {
            Expect.That(await harness.CountRow(asA, table, row) == 1, "Control: space A cannot see its own message.");
            Expect.That(await harness.CountRow(asB, table, row) == 0, "Space B selected space A's message by key.");
        }

        foreach (var row in theirs)
        {
            Expect.That(await harness.CountRow(asB, table, row) == 1, "Control: space B cannot see its own message.");
            Expect.That(await harness.CountRow(asA, table, row) == 0, "Space A selected space B's message by key.");
        }

        (await Kinds(harness, asA, table, ours)).Should().BeEquivalentTo(["handoff", "text"]);
    }

    #endregion

    #region Private Methods

    private static async Task<IReadOnlyList<string>> Kinds(
        IsolationHarness harness,
        TenantSession session,
        TableUnderTest table,
        IEnumerable<SeededRow> rows)
    {
        List<string> kinds = [];

        foreach (var row in rows)
        {
            using var contents = JsonDocument.Parse((string)(await harness.Snapshot(session, table, row))["contents"]!);
            kinds.AddRange(contents.RootElement.GetProperty("parts").EnumerateArray()
                .Select(part => part.GetProperty("type").GetString()!));
        }

        return kinds;
    }

    #endregion
}
