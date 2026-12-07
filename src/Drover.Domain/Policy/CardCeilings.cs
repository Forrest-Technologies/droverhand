namespace Drover.Domain.Policy;

/// <summary>The deployment limits on the cards a bot can store in a reply.</summary>
public sealed record CardCeilings(
    int MaxCardsPerReply,
    int MaxCardBytes,
    int MaxCardReplies,
    int MaxCardChoices,
    int MaxCardFormFields,
    int MaxCardChecklistItems,
    int MaxCardTableColumns,
    int MaxCardTableRows,
    int MaxCardBoardFigures,
    int MaxCardBoardStates,
    int MaxCardBoardRows);
