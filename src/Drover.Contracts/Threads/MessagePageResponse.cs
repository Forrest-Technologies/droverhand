namespace Drover.Contracts.Threads;

/// <summary>
/// One page of a conversation's messages, oldest first, as <c>GET threads/{id}/messages/page</c> returns it. A page
/// starts with the person's message that opens a turn, or with the conversation's first message, so a turn is never
/// cut. <see cref="HasEarlier"/> says whether messages come before the page: ask for them with the position of its
/// first message as <c>before</c>.
/// </summary>
public sealed record MessagePageResponse(IReadOnlyList<MessageResponse> Messages, bool HasEarlier);


/// <summary>How much one read of a conversation's pages may ask for. The server refuses or clamps anything beyond.</summary>
public static class ConversationPages
{
    #region Constants

    /// <summary>The most messages a page is read from, before it widens back to the start of a turn.</summary>
    public const int MostMessages = 200;

    /// <summary>The most root runs one read of tool events may name.</summary>
    public const int MostToolEventRuns = 100;

    #endregion
}
