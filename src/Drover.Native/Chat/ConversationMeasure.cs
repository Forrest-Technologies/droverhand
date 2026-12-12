namespace Drover.Native.Chat;

/// <summary>The reading width shared by the messages, live activity and composer.</summary>
internal static class ConversationMeasure
{
    public static double For(ChatWidth width) => width switch
    {
        ChatWidth.Wide => Tokens.Number("DvWorkWidth"),
        ChatWidth.Full => double.PositiveInfinity,
        _ => Tokens.Number("DvMeasure"),
    };
}
