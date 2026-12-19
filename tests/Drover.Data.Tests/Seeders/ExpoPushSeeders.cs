namespace Drover.Data.Tests.Seeders;

public sealed class ExpoPushRegistrationSeeder : PlainSeeder<ExpoPushRegistration>
{
    protected override Dictionary<string, object?> Columns(SeedRow seed) => new()
    {
        ["id"] = Guid.CreateVersion7(),
        ["installation_id"] = Guid.CreateVersion7(),
        ["token"] = $"ExponentPushToken[{seed.Unique("expo")}]",
        ["created_at"] = DateTimeOffset.UtcNow,
        ["updated_at"] = DateTimeOffset.UtcNow,
    };
}
