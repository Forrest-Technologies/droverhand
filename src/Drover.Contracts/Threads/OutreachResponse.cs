namespace Drover.Contracts.Threads;

/// <summary>
/// What a message a bot wrote on its own is, for the person it was written to. <see cref="Kind"/> is heads_up, prep,
/// draft_ready, open_loop, idea or morning_brief. <see cref="State"/> is sent or dismissed. <see cref="Feedback"/> is
/// useful or less_of_this once the person answered, and null before. <see cref="DraftThreadId"/> is the conversation that
/// holds the approval card for a prepared draft, and null on every other kind.
/// </summary>
public sealed record OutreachResponse(
    string Kind, string State, string? Feedback, Guid? DraftThreadId, OutreachApprovalResponse? Approval = null);


/// <summary>A tool request carried by outreach, with its current decision and the redacted arguments shown for review.</summary>
public sealed record OutreachApprovalResponse(Guid ToolCallId, string State, string? Arguments);


/// <summary>The person's answer to an outreach message: <c>useful</c>, <c>less_of_this</c>, or null to take the answer back.</summary>
public sealed record OutreachFeedbackRequest(string? Feedback);


/// <summary>
/// The person puts an outreach message down. With <see cref="StopReminding"/> they also ask not to hear about its topic
/// again, which adds the topic to their muted topics for the bot.
/// </summary>
public sealed record OutreachDismissRequest(bool StopReminding = false);
