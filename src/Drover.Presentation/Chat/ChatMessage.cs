namespace Drover.Ui.Chat;

/// <summary>
/// One message as the conversation shows it. <see cref="Streaming"/> is true while a bot's text is still arriving.
/// <see cref="Pending"/> is true for a person's message sent while the bot was working that the bot has not read yet.
/// <see cref="Tools"/> are the bot's tool calls that follow its words, in the order it made them. <see cref="Files"/>
/// are the files the message carries. <see cref="Reasoning"/> is what the bot reasoned before its words, when its model
/// shared that, and <see cref="Sources"/> are the sources its words cite.
/// <see cref="SentBy"/> says, in words, that a schedule sent the message for the person, who did not type it.
/// <see cref="Quote"/> is the question a card answer quotes, or the earlier message a reply quotes.
/// <see cref="RunId"/> is the run that wrote a bot's message; <see cref="EndsReply"/> is true on the last words of a
/// finished run when the reader can see its usage. <see cref="ActivityRunId"/> links the run's last stored reply to its activity.
/// <see cref="Model"/> is the model that wrote a bot's stored message, when the server kept it.
/// <see cref="Versions"/> switches between the versions of a person's message, or of a reply, where there are several.
/// <see cref="MayEdit"/> and <see cref="MayRegenerate"/> offer a new version of the last message and the last reply.
/// <see cref="Reactions"/> is how each reaction key stands on the message, in reaction key order. <see cref="Withheld"/>
/// is true for a message a rule kept from the bot.
/// </summary>
public sealed record ChatMessage(string Key, bool FromPerson, string Text, bool Streaming = false, bool Pending = false)
{
    #region Properties

    public DateTimeOffset? At { get; init; }

    public IReadOnlyList<ToolCard> Tools { get; init; } = [];

    public string? SentBy { get; init; }

    /// <summary>
    /// What another system sent with the call that started a routine, as text. It is material from outside, shown
    /// apart from the message and closed until a person opens it.
    /// </summary>
    public string? ReceivedWithCall { get; init; }

    public QuoteView? Quote { get; init; }

    public bool MayReply { get; init; }

    public IReadOnlyList<SharedFile> Files { get; init; } = [];

    public string? Reasoning { get; init; }

    public IReadOnlyList<SourceLink> Sources { get; init; } = [];

    /// <summary>True while the bot reasons and none of its words have arrived: the message says it is thinking.</summary>
    public bool Thinking => Streaming && Text.Length == 0 && Reasoning is not null;

    public Guid? RunId { get; init; }

    public bool EndsReply { get; init; }

    /// <summary>
    /// True on the last words of a finished run, for everyone who sees them: where the reply's footer stands. Unlike
    /// <see cref="EndsReply"/>, it does not depend on who may read what the reply used.
    /// </summary>
    public bool FinishesReply { get; init; }

    public Guid? ActivityRunId { get; init; }

    public string? Model { get; init; }

    public VersionSwitch? Versions { get; init; }

    /// <summary>True when a person rewrote the words of this message in place: the message says so.</summary>
    public bool Edited { get; init; }

    /// <summary>
    /// False when the message is another member's (or a reply written for one), which the reader may copy but not
    /// change. True when nobody can tell, as before there is a reader.
    /// </summary>
    public bool Owned { get; init; } = true;

    public bool Steers { get; init; }

    public Guid? SteerableRunId { get; init; }

    public bool CanSteer => SteerableRunId is not null && FromPerson && Owned && Pending && !Steers && !Withheld && SentBy is null;

    /// <summary>The person's own message may be edited and sent again: offered on every message, not only the last.</summary>
    public bool MayResend { get; init; }

    /// <summary>A reply may be written again: offered on every reply, not only the last.</summary>
    public bool MayAnother { get; init; }

    /// <summary>
    /// The message's words may be rewritten in place: a reply's last words once its run is over, or a message of the
    /// person's own that is still waiting to be sent.
    /// </summary>
    public bool MayChangeText { get; init; }

    /// <summary>The message may be deleted, with the rest of its reply when it is one.</summary>
    public bool MayDelete { get; init; }

    /// <summary>
    /// The conversation may be forked here into a side chat: at any stored message that is part of the conversation
    /// and is not being written now.
    /// </summary>
    public bool MayFork { get; init; }

    public bool MayEdit { get; init; }

    public bool MayRegenerate { get; init; }

    /// <summary>
    /// True when a completed bot reply contains only a raw tool-call protocol envelope instead of an answer or a
    /// structured tool call. <see cref="Text"/> keeps the original response for copy, export, and activity.
    /// </summary>
    public bool UnusableToolRequest { get; init; }

    /// <summary>
    /// True for a bot's message that goes on the turn begun by the message before it: the same run, nothing from a
    /// person between. It stands under that message without a head of its own. Set by <see cref="TurnLedger.InTurns"/>.
    /// </summary>
    public bool ContinuesTurn { get; init; }

    /// <summary>
    /// The work of a bot's turn done before this message's words, since the words before them: its reasoning and its
    /// calls in order, a run of three or more calls of one tool as one step. It stands just above the words. Null
    /// where there is none, and where the work is drawn as cards, as in handed work.
    /// </summary>
    public IReadOnlyList<LedgerStep>? Ledger { get; init; }

    /// <summary>
    /// The work done after this message's words, on the turn's last message only: what the bot is doing, or did, once
    /// it last said something. It stands just under the words. Null where there is none.
    /// </summary>
    public IReadOnlyList<LedgerStep>? LedgerAfter { get; init; }

    /// <summary>True for a message a rule kept from the bot: it is shown, but it takes no reaction.</summary>
    public bool Withheld { get; init; }

    /// <summary>How each reaction key stands on the message, in reaction key order, when it has any.</summary>
    public IReadOnlyList<ReactionSummary> Reactions { get; init; } = [];

    /// <summary>
    /// The rule DroverHand offered to keep from this person's own message. Null when there is none, and on anyone
    /// else's message. The same card is kept across redraws.
    /// </summary>
    public RuleSuggestionCardViewModel? Suggestion { get; init; }

    /// <summary>
    /// The quiet row under a message the bot wrote on its own: its "On its own" label and the chips. Null on every
    /// other message. The same card is kept across redraws.
    /// </summary>
    public OutreachCardViewModel? Outreach { get; init; }

    #endregion
}


/// <summary>
/// Where a message or reply stands among the versions of its place: <see cref="Number"/> of <see cref="Count"/>, and
/// the version before and after it to show instead. <see cref="Enabled"/> is false while the bot works, when the
/// server would not switch.
/// </summary>
public sealed record VersionSwitch(int Number, int Count, Guid? Previous, Guid? Next, bool Enabled = true)
{
    #region Public Methods

    /// <summary>The switch for <paramref name="id"/> among <paramref name="versions"/>, or null when it is not one of them.</summary>
    public static VersionSwitch? For(Guid id, IReadOnlyList<Guid> versions)
    {
        var index = versions.ToList().IndexOf(id);
        return index < 0 || versions.Count < 2
            ? null
            : new(index + 1, versions.Count, index > 0 ? versions[index - 1] : null, index < versions.Count - 1 ? versions[index + 1] : null);
    }

    #endregion
}
