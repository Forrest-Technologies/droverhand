namespace Drover.Data.Tests.Seeders;

public sealed class ConnectorSeeder : PlainSeeder<Connector>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Public Methods

    public override async Task<IReadOnlyDictionary<string, object?>> Insert(
        IsolationHarness harness,
        TenantSession session,
        TableUnderTest table,
        RowPlacement placement,
        IReadOnlyDictionary<string, object?> values)
    {
        // A connector requires a membership for its audience user in the same space; the membership cascade stays intact.
        var audienceUserId = (Guid)values["audience_user_id"]!;
        await session.Execute(
            """
            INSERT INTO memberships (id, space_id, user_id, role)
            VALUES (@id, @space, @user, 'member')
            ON CONFLICT (space_id, user_id) DO NOTHING
            """,
            ("id", Guid.CreateVersion7()),
            ("space", placement.SpaceId),
            ("user", audienceUserId));

        return await base.Insert(harness, session, table, placement, values);
    }

    #endregion

    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["name"] = seed.Unique("laptop"),
        ["platform"] = "linux",
        ["version"] = "1.0.0",
        ["folders"] = """[{"name":"site","path":"/home/sam/site"}]""",
        ["agents"] = """["sample-agent"]""",
        ["allow_routines"] = false,
        ["allow_shared"] = false,
        ["paired_at"] = DateTimeOffset.UtcNow,
        ["credential_stamp"] = Guid.CreateVersion7(),
        ["last_seen_at"] = DateTimeOffset.UtcNow,
    };

    #endregion
}


public sealed class ConnectorJobSeeder : PlainSeeder<ConnectorJob>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["connector_id"] = seed.Parent("connectors"),
        ["tool_call_id"] = Guid.CreateVersion7(),
        ["kind"] = "run",
        ["request"] = """{"command":"echo hi","folder":"/home/sam/site"}""",
        ["status"] = "queued",
        ["unattended"] = false,
        ["shared"] = false,
    };

    #endregion
}


public sealed class ConnectorThreadApprovalSeeder : PlainSeeder<ConnectorThreadApproval>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["connector_id"] = seed.Parent("connectors"),
        ["thread_id"] = Guid.CreateVersion7(),
        ["bot_id"] = Guid.CreateVersion7(),
        ["scope"] = "screen",
        ["approved_by"] = seed.Placement.User,
        ["approved_shared"] = false,
    };

    #endregion
}


public sealed class ConnectorBotSeeder : PlainSeeder<ConnectorBot>
{
    #region Properties

    public override bool ForOnePersonOnly => true;

    #endregion

    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["connector_id"] = seed.Parent("connectors"),
        ["bot_id"] = seed.Parent("bots"),
    };

    #endregion
}
