namespace Drover.Contracts.Bots;

public record RoutineCallAuth(
    [property: JsonPropertyName("preset")] string? PresetId = null,
    string? Scheme = null,
    string? SignatureHeader = null,
    string? Prefix = null,
    string? Encoding = null,
    string? SignedContent = null,
    string? TimestampHeader = null,
    int? ToleranceSeconds = null,
    string? DeliveryIdHeader = null,
    string? EventHeader = null,
    string? RepositoryPointer = null,
    string? LabelPointer = null,
    string? KeyEncoding = null);

public sealed record RoutineCallAuthRequest : RoutineCallAuth
{
    #region Properties

    public string? Secret { get; init; }

    #endregion

    #region Public Methods

    public override string ToString() => nameof(RoutineCallAuthRequest);

    #endregion
}

public sealed record RoutineCallPreset(string Id, string Name, RoutineCallAuth Auth);

public sealed record RoutineEventFilter(
    IReadOnlyList<string>? Kinds = null,
    IReadOnlyList<string>? Repositories = null,
    IReadOnlyList<string>? Labels = null,
    IReadOnlyList<RoutineFieldCondition>? Fields = null,
    IReadOnlyList<string>? Contains = null);

public sealed record RoutineFieldCondition(
    [property: JsonPropertyName("pointer")] string JsonPointer,
    [property: JsonPropertyName("values")] IReadOnlyList<string> Matches);

public sealed record RoutineCallRefusal(DateTimeOffset At, string Reason);
