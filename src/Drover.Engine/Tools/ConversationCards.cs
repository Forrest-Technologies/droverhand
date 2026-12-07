namespace Drover.Engine.Tools;

/// <summary>The built-in tool that returns a validated card through the ordinary tool result.</summary>
public static class ConversationCards
{
    #region Properties

    public const string ShowName = "conversation.show";

    public const string RunGuidance =
        """
        Inline UI: you have the conversation_show tool to render native UI cards directly in the conversation.
        Use conversation_show with kind "board" for stock quotes, metrics, status, and figures, "table" for
        comparisons, and "checklist", "form", "choices", or "replies" for progress and interactive input.
        A board card is a snapshot of current figures, not an auto-refreshing widget. When asked for a live or
        refreshing quote, widget, or dashboard, fetch the current figures and show them now with conversation_show
        (kind "board"), and say it is a snapshot that can be refreshed on request.
        Never build a sandbox HTML page or take screenshots to show a UI unless the person explicitly asks for a file
        or a web page.
        """;

    public const string VoiceCallGuidance =
        "During a voice call, calling conversation_show posts the card in chat while you speak a short summary.";

    #endregion

    #region Public Methods

    public static IServiceCollection AddConversationCards(this IServiceCollection services) =>
        services.AddSingleton(provider => Show(PolicyService.Cards(provider.GetRequiredService<IOptions<DeploymentPolicyOptions>>().Value.Rules)));

    public static BuiltinTool Show(CardCeilings limits) =>
        new(
            ShowName,
            "Show a card",
            """
            Renders an inline UI card in the conversation at the end of your reply. Use this tool whenever the person
            asks for a UI, quote, live or refreshing widget, figures, or structured display. Never build a sandbox
            HTML page or take screenshots to show a UI unless the person explicitly asks for a file or a web page.
            Kinds: board (snapshot of current figures, stock quotes, metrics, and status; for live or refreshing asks,
            show current figures as a board now and say it is a snapshot that can be refreshed on request), table
            (structured comparisons), checklist (step progress), form (short structured input), choices (pick from
            options), and replies (quick reply buttons). DroverHand adds "Something else" to choices so the person can
            answer in their own words. Their answer becomes their next message. Do not use a card to ask for a
            password or key.
            """,
            ConversationCardSchema.Build(limits),
            ToolSensitivity.Read,
            (call, _) => Task.FromResult(Write(call, limits)))
        {
            Risk = ToolRisk.Contained,
            IsIdempotent = true,
        };

    #endregion

    #region Private Methods

    private static JsonElement Write(BuiltinToolCall call, CardCeilings limits)
    {
        if (call.EarlierCallsOfSameTool >= limits.MaxCardsPerReply)
        {
            throw new BuiltinToolException($"A reply can show at most {limits.MaxCardsPerReply} cards.");
        }

        var card = ConversationCardValidation.Read(call.RedactJson(call.Arguments), limits);
        var stored = JsonSerializer.SerializeToUtf8Bytes<CardSpec>(card with { Fallback = CardText.Plain(card) });

        if (stored.Length > limits.MaxCardBytes)
        {
            throw new BuiltinToolException($"A card is at most {limits.MaxCardBytes} bytes.");
        }

        return JsonElement.Parse(stored);
    }

    #endregion
}
