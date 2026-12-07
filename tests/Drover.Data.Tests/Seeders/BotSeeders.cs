namespace Drover.Data.Tests.Seeders;

public sealed class BotSeeder : PlainSeeder<Bot>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["name"] = seed.Unique("bot"),
        ["handle"] = seed.Unique("handle"),
        ["description_for_bots"] = string.Empty,
        ["instructions"] = string.Empty,
        ["model_connection_id"] = seed.Parent("model_connections"),
        ["model"] = "test-model",
        ["sandbox_policy"] = "none",
        ["status"] = "active",
        ["depth"] = 0,
    };
}

public sealed class BotAncestorSeeder : PlainSeeder<BotAncestor>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["ancestor_bot_id"] = seed.Parent("bots"),
        ["descendant_bot_id"] = seed.Parent("bots"),
        ["distance"] = 0,
    };
}

public sealed class BotSandboxShareSeeder : PlainSeeder<BotSandboxShare>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["bot_id"] = seed.Parent("bots"),
        ["shared_with_bot_id"] = seed.Parent("bots"),
    };
}

public sealed class BotScheduleSeeder : PlainSeeder<BotSchedule>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["bot_id"] = seed.Parent("bots"),
        ["owner_user_id"] = seed.Placement.User,
        ["trigger"] = "call",
        ["cron"] = string.Empty,
        ["time_zone"] = string.Empty,
        ["call_key"] = seed.Unique("call"),
        ["call_auth"] = "{}",
        ["call_signing_secret_id"] = seed.Parent("secrets"),
        ["prompt"] = "Summarize the day.",
        ["thread_mode"] = "new_thread",
        ["enabled"] = true,
    };
}


public sealed class RoutineDeliverySeeder : PlainSeeder<RoutineDelivery>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["schedule_id"] = seed.Parent("bot_schedules"),
        ["delivery_id"] = seed.Unique("delivery"),
        ["outcome"] = "started",
    };
}

public sealed class ToolGrantSeeder : PlainSeeder<ToolGrant>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["bot_id"] = seed.Parent("bots"),
        ["tool_id"] = seed.Parent("tools"),
        ["effect"] = "allow",
        ["review_state"] = "current",
        ["granted_by_bot_id"] = seed.Parent("bots"),
        ["granted_by_user_id"] = seed.Placement.User,
    };
}

public sealed class BotRuleSeeder : PlainSeeder<BotRule>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["bot_id"] = seed.Parent("bots"),
        ["name"] = "Ask before anything that writes",
        ["enabled"] = true,
        ["position"] = 0,
        ["checkpoint"] = "before_tool",
        ["effect"] = "ask",
        ["created_by_user_id"] = seed.Placement.User,
    };

    // A rule for all bots is the other shape a rule row has: no bot, locked, and so off for no bot. Seeded beside the
    // bot's rule so it keeps its row-level security coverage.
    public override IReadOnlyList<IReadOnlyDictionary<string, object?>> ExtraRows(SeedRow seed) =>
    [
        new Dictionary<string, object?>
        {
            ["id"] = Guid.CreateVersion7(),
            ["bot_id"] = null,
            ["name"] = "Sample rule for all bots",
            ["enabled"] = true,
            ["position"] = 0,
            ["checkpoint"] = "before_reply",
            ["effect"] = "block",
            ["locked"] = true,
            ["created_by_user_id"] = seed.Placement.User,
        },
    ];
}

public sealed class ExtensionInstallSeeder : PlainSeeder<ExtensionInstall>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["package_id"] = seed.Unique("sample.extension"),
        ["name"] = "Sample extension",
        ["description"] = string.Empty,
        ["content_hash"] = new string('0', 64),
        ["tool_connection_id"] = seed.Parent("tool_connections"),
        ["installed_by_user_id"] = seed.Placement.User,
        ["installed_at"] = DateTimeOffset.UnixEpoch,
    };
}

public sealed class LookJobSeeder : PlainSeeder<LookJob>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["bot_id"] = seed.Parent("bots"),
        ["started_by_user_id"] = seed.Placement.User,
        ["status"] = "Working",
        ["step"] = "Waiting",
        ["description"] = "A sample character.",
        ["owns_source"] = false,
    };
}
