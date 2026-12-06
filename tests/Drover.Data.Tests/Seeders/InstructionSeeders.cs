namespace Drover.Data.Tests.Seeders;

public sealed class SpaceInstructionSeeder : PlainSeeder<SpaceInstruction>
{
    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["name"] = seed.Unique("block"),
        ["text"] = "Sample house rule.",
        ["position"] = 0,
    };

    #endregion
}

public sealed class UserOutputStyleSeeder : PlainSeeder<UserOutputStyle>
{
    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["text"] = "Sample style: keep it brief.",
        ["updated_at"] = DateTimeOffset.UtcNow,
    };

    #endregion
}
