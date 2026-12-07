namespace Drover.Data.Tests.Seeders;

public sealed class GitAccountSeeder : PlainSeeder<GitAccount>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["host"] = "github",
        ["external_id"] = seed.Unique("installation"),
        ["login"] = seed.Unique("o"),
        ["kind"] = "organization",
        ["connected_by_user_id"] = seed.Placement.User,
    };
}

public sealed class GitAccessSeeder : PlainSeeder<GitAccess>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["git_account_id"] = seed.Parent("git_accounts"),
        ["bot_id"] = seed.Parent("bots"),
        ["access"] = "read",
        ["repositories"] = new List<string> { "sample-repository" },
        ["granted_by_user_id"] = seed.Placement.User,
    };
}
