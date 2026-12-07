namespace Drover.Data.Tests.Seeders;

public sealed class BotInitiativeSeeder : PlainSeeder<BotInitiative>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Row Values

    protected override Dictionary<string, object?> Columns(SeedRow seed) =>
        new() { ["bot_id"] = seed.Parent("bots") };

    #endregion
}


public sealed class BotPlanSeeder : PlainSeeder<BotPlan>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Row Values

    protected override Dictionary<string, object?> Columns(SeedRow seed) =>
        new() { ["bot_id"] = seed.Parent("bots") };

    #endregion
}


public sealed class OutreachItemSeeder : PlainSeeder<OutreachItem>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Row Values

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["bot_id"] = seed.Parent("bots"),
        ["kind"] = "heads_up",
        ["text"] = "Your review is at ten.",
        ["fingerprint"] = new string('a', 64),
    };

    #endregion
}
