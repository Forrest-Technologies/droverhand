namespace Drover.Engine.Bots;

public static class CallPresets
{
    #region Constants

    public const string Custom = "custom";
    public const string Standard = "standard_webhooks";

    #endregion

    #region Properties

    public static IReadOnlyList<RoutineCallPreset> All { get; } = Array.AsReadOnly<RoutineCallPreset>(
    [
        new(Standard, "Standard Webhooks", new(
            Standard, "hmac_sha256", "webhook-signature", "v1,", "base64", "id.timestamp.body",
            "webhook-timestamp", 300, "webhook-id")),
        new(Custom, "Custom", new(Custom, "hmac_sha256", Encoding: "hex", SignedContent: "body")),
    ]);

    #endregion

    #region Public Methods

    public static RoutineCallAuth? Resolve(RoutineCallAuthRequest input) =>
        input.PresetId switch
        {
            null or Custom => new(
                Custom, input.Scheme ?? "hmac_sha256", input.SignatureHeader, input.Prefix ?? string.Empty,
                input.Encoding ?? "hex", input.SignedContent ?? "body", input.TimestampHeader,
                input.ToleranceSeconds, input.DeliveryIdHeader, input.EventHeader, input.RepositoryPointer, input.LabelPointer),
            Standard => All[0].Auth,
            _ => null,
        };

    #endregion
}
