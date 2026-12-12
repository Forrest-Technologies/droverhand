namespace Drover.Domain.Models;

/// <summary>An estimate for request planning, independent of the provider's billing tokenizer.</summary>
public static class TokenEstimate
{
    #region Public Methods

    public static long Text(string? text) => FromLength(text?.Length ?? 0);

    public static long Json(JsonElement value) => FromLength(JsonLength(value));

    /// <summary>Count the same UTF-16 units as GetRawText without allocating the string.</summary>
    public static int JsonLength(JsonElement value) =>
        Encoding.UTF8.GetCharCount(JsonMarshal.GetRawUtf8Value(value));

    public static long Message(ModelChatMessage message) => 4 + message.Contents.Sum(content => content switch
    {
        ModelText text => Text(text.Text),
        ModelReasoning reasoning => Text(reasoning.Text) + Text(reasoning.ProtectedData),
        ModelToolCall call => Text(call.Name) + Text(call.CallId) + Json(call.Arguments),
        ModelToolResult result => Text(result.CallId) + Json(result.Result),
        ModelData or ModelUri => 1600L,
        _ => 0L,
    });

    public static long Request(ModelChatRequest request) =>
        request.Messages.Sum(Message) + Text(request.Options.Instructions) +
        (request.Options.ResponseSchema is { } schema ? Json(schema) : 0) +
        (request.Options.Tools?.Sum(tool => Text(tool.Name) + Text(tool.Description) + Json(tool.Schema)) ?? 0);

    public static double Calibration(long measured, long raw) => Math.Clamp((double)measured / Math.Max(1, raw), 0.5, 2);

    #endregion

    #region Private Methods

    private static long FromLength(int length) => (length * 5L + 15) / 16;

    #endregion
}
