
namespace Drover.Data.Repositories;

/// <summary>Reads and writes the rule suggestions in the tenant's scope; never opens one of its own.</summary>
public sealed class RuleSuggestionRepository(DroverDbContext db)
{
    #region Public Methods

    public void Add(RuleSuggestion suggestion) => db.RuleSuggestions.Add(suggestion);

    /// <summary>Locks the row so two answers cannot both go through.</summary>
    public async Task<RuleSuggestion?> GetForUpdate(Guid id, CancellationToken cancellationToken) =>
        (await db.RuleSuggestions.FromSql($"SELECT * FROM rule_suggestions WHERE id = {id} FOR UPDATE").ToListAsync(cancellationToken))
            .SingleOrDefault();

    /// <summary>The suggestions for these messages that the person was given, for the message list to carry.</summary>
    public Task<List<RuleSuggestion>> ListForMessages(IReadOnlyCollection<Guid> messageIds, Guid userId, CancellationToken cancellationToken) =>
        db.RuleSuggestions
            .AsNoTracking()
            .Where(suggestion => messageIds.Contains(suggestion.MessageId) && suggestion.UserId == userId)
            .ToListAsync(cancellationToken);

    /// <summary>Whether a suggestion is waiting in this conversation, for whoever wrote it.</summary>
    public Task<bool> AnyWaiting(Guid threadId, CancellationToken cancellationToken) =>
        db.RuleSuggestions.AnyAsync(suggestion => suggestion.ThreadId == threadId && suggestion.Status == RuleSuggestionStatus.Waiting, cancellationToken);

    /// <summary>Which of these statement keys, if any, were already declined for this bot.</summary>
    public Task<List<string>> DeclinedKeys(Guid botId, IReadOnlyCollection<string> statementKeys, CancellationToken cancellationToken) =>
        db.RuleSuggestions
            .Where(suggestion => suggestion.BotId == botId && statementKeys.Contains(suggestion.StatementKey) && suggestion.Status == RuleSuggestionStatus.Declined)
            .Select(suggestion => suggestion.StatementKey)
            .Distinct()
            .ToListAsync(cancellationToken);

    #endregion
}
