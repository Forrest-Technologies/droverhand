namespace Drover.Data.Tests.Seeders;

public sealed class RuleSuggestionSeeder : PlainSeeder<RuleSuggestion>
{
    #region Protected Methods

    protected override Dictionary<string, object?> Columns(SeedRow seed)
    {
        // The suite seeds the message and the thread apart, so they are different conversations. Sharing the
        // message's thread would move that message and leave a suggestion that still names the other thread.
        // A probe aimed at another space's thread keeps that thread, so the foreign key is what refuses the row.
        // The row is declined, not waiting: one waiting suggestion per thread is unique, and the suite inserts a
        // second row to prove a foreign key.
        var threadId = seed.ParentSpaceId("threads") != seed.Placement.SpaceId
            ? seed.Parent("threads")
            : seed.ParentOf("messages", "threads");

        return new()
        {
            ["id"] = Guid.CreateVersion7(),
            ["thread_id"] = threadId,
            ["message_id"] = seed.Parent("messages"),
            ["bot_id"] = seed.Parent("bots"),
            ["user_id"] = seed.Placement.User,
            ["statement"] = "Always ask me before sending an email.",
            ["statement_key"] = new string('a', 64),
            ["checkpoint"] = "before_tool",
            ["effect"] = "ask",
            ["tool_scope"] = "changes",
            ["status"] = "declined",
        };
    }

    #endregion
}
