namespace Drover.Engine.Bots;

public static class CallPresets
{
    #region Constants

    public const string Custom = "custom";
    public const string Standard = "standard_webhooks";

    public const string Utf8Key = "utf8";

    public const string PrefixedBase64Key = "whsec_base64";

    #endregion

    #region Properties

    public static IReadOnlyList<RoutineCallPreset> All { get; } = Array.AsReadOnly<RoutineCallPreset>(
    [
        new(Standard, "Standard Webhooks", new(
            Standard, "hmac_sha256", "webhook-signature", "v1,", "base64", "id.timestamp.body",
            "webhook-timestamp", 300, "webhook-id", KeyEncoding: PrefixedBase64Key)),
        new(Custom, "Custom", new(Custom, "hmac_sha256", Encoding: "hex", SignedContent: "body", KeyEncoding: Utf8Key)),
    ]);

    #endregion

    #region Public Methods

    public static RoutineCallAuth? Resolve(RoutineCallAuthRequest input)
    {
        var id = input.PresetId ?? Custom;
        var template = All.FirstOrDefault(preset => preset.Id == id)?.Auth;
        if (template is null || template.SignatureHeader is not null)
        {
            return template;
        }

        return template with
        {
            Scheme = input.Scheme ?? template.Scheme,
            SignatureHeader = input.SignatureHeader,
            Prefix = input.Prefix ?? string.Empty,
            Encoding = input.Encoding ?? template.Encoding,
            SignedContent = input.SignedContent ?? template.SignedContent,
            TimestampHeader = input.TimestampHeader,
            ToleranceSeconds = input.ToleranceSeconds,
            DeliveryIdHeader = input.DeliveryIdHeader,
            EventHeader = input.EventHeader,
            RepositoryPointer = input.RepositoryPointer,
            LabelPointer = input.LabelPointer,
            KeyEncoding = input.KeyEncoding ?? template.KeyEncoding,
        };
    }

    #endregion
}
