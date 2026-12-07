namespace Drover.Domain.Models;

/// <summary>Prices per million tokens and per generated image, in <see cref="Currency"/>. A null price means unknown.</summary>
public sealed record ModelPricing
{
    #region Properties

    public decimal? ImagePerGeneration { get; init; }

    public decimal? InputPerMillion { get; init; }

    public decimal? OutputPerMillion { get; init; }

    public decimal? CachedInputPerMillion { get; init; }

    public string Currency { get; init; } = "USD";

    #endregion
}
