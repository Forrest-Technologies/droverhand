namespace Drover.Engine.Bots;

internal static class CallSettings
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    #endregion

    #region Public Methods

    public static string? Write<T>(T? value) where T : class =>
        value is null ? null : JsonSerializer.Serialize(value, json);

    public static T? Read<T>(string? value) where T : class =>
        value is null ? null : JsonSerializer.Deserialize<T>(value, json);

    public static string? Validate(RoutineCallAuth? auth, string? secret, RoutineEventFilter? filter)
    {
        if (auth is not null && (!ValidAuth(auth) || Write(auth)!.Length > FieldLimits.ProjectInstructions))
        {
            return "Choose a valid signature header, format, and signed content.";
        }

        if (secret is not null && (string.IsNullOrWhiteSpace(secret) || secret.Length > FieldLimits.AvatarApiKey
            || (auth?.KeyEncoding == CallPresets.PrefixedBase64Key && !ValidPrefixedKey(secret))))
        {
            return "Enter a signing secret in the selected format.";
        }

        if (filter is null)
        {
            return null;
        }

        if (auth is null)
        {
            return "Choose signed delivery verification before adding an event filter.";
        }

        if (filter.Kinds is { Count: > 0 } && auth.EventHeader is null)
        {
            return "This preset has no event header to filter on.";
        }

        if (filter.Repositories is { Count: > 0 } && auth.RepositoryPointer is null)
        {
            return "This preset has no repository field to filter on.";
        }

        if (filter.Labels is { Count: > 0 } && auth.LabelPointer is null)
        {
            return "This preset has no label field to filter on.";
        }

        return Write(filter)!.Length > FieldLimits.ProjectInstructions
            || !ValidValues(filter.Kinds) || !ValidValues(filter.Repositories) || !ValidValues(filter.Labels)
            || !ValidValues(filter.Contains)
            || filter.Fields?.Any(field => field is null || !EventFilter.IsPointer(field.JsonPointer)
                || field.Matches is not { Count: > 0 } || !ValidValues(field.Matches)) is true
            ? "Use valid field pointers and nonempty filter values within the text limit."
            : null;
    }

    #endregion

    #region Private Methods

    private static bool ValidAuth(RoutineCallAuth auth) =>
        auth.Scheme == "hmac_sha256"
        && auth.Encoding is "hex" or "base64"
        && auth.KeyEncoding is CallPresets.Utf8Key or CallPresets.PrefixedBase64Key
        && auth.SignedContent is "body" or "id.timestamp.body"
        && auth.SignatureHeader is not null && ValidHeader(auth.SignatureHeader)
        && ValidHeader(auth.DeliveryIdHeader) && ValidHeader(auth.EventHeader) && ValidHeader(auth.TimestampHeader)
        && auth.Prefix is { Length: <= FieldLimits.HeaderName } && auth.Prefix.All(character => character is > ' ' and <= '~')
        && (auth.SignedContent == "id.timestamp.body"
            ? auth.TimestampHeader is not null && auth.ToleranceSeconds is > 0 && auth.DeliveryIdHeader is not null
            : auth.TimestampHeader is null && auth.ToleranceSeconds is null)
        && (auth.RepositoryPointer is null || EventFilter.IsPointer(auth.RepositoryPointer))
        && (auth.LabelPointer is null || EventFilter.IsPointer(auth.LabelPointer));

    private static bool ValidHeader(string? header) =>
        header is null || (header.Length is > 0 and <= FieldLimits.HeaderName
            && header.All(character => char.IsAsciiLetterOrDigit(character) || "!#$%&'*+-.^_`|~".Contains(character)));

    private static bool ValidPrefixedKey(string secret)
    {
        Span<byte> decoded = stackalloc byte[FieldLimits.AvatarApiKey];
        return secret.StartsWith("whsec_", StringComparison.Ordinal)
            && Convert.TryFromBase64Chars(secret.AsSpan(6), decoded, out var length)
            && length > 0;
    }

    private static bool ValidValues(IReadOnlyList<string>? values) =>
        values is null || values.All(value => !string.IsNullOrEmpty(value));

    #endregion
}
