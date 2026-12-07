namespace Drover.Engine.Models;

/// <summary>What an admin may say about a model, and the sentence for each way it can be wrong.</summary>
public static class ModelSettingsRules
{
    #region Private Fields

    public const string SizeProblem = "Enter a size of 1 token or more.";

    public const string PriceProblem = "Enter a price of zero or more per million tokens.";

    public const string CurrencyProblem = "Enter a three letter currency code, such as USD.";

    public const string EffortsNeedReasoningProblem = "Choose effort levels only for a model that thinks before answering.";

    public const string EffortProblem = "Choose effort levels from minimal, low, medium, high, xhigh and max.";

    public const string WebSearchWordProblem = "Web search is off, automatic or on.";

    public const int MaxPriceDecimals = 6;

    #endregion

    #region Public Methods

    /// <summary>The sentence for the first thing wrong with the abilities, or null when they can be stored.</summary>
    public static string? FindProblem(ModelCapabilityOverrides abilities, bool reasoningInEffect)
    {
        if (abilities.ContextTokens is < 1 || abilities.MaxOutputTokens is < 1)
        {
            return SizeProblem;
        }

        if (abilities.ReasoningEfforts is not { Count: > 0 } requested)
        {
            return null;
        }

        if (requested.Any(effort => !ModelEffortLevels.All.Contains(effort, StringComparer.Ordinal)))
        {
            return EffortProblem;
        }

        return reasoningInEffect ? null : EffortsNeedReasoningProblem;
    }

    /// <summary>The sentence for the first thing wrong with the prices, or null when they can be stored.</summary>
    public static string? FindProblem(ModelPricing prices, string? currency)
    {
        if (!IsPrice(prices.InputPerMillion) || !IsPrice(prices.OutputPerMillion) || !IsPrice(prices.CachedInputPerMillion))
        {
            return PriceProblem;
        }

        return currency is null || IsCurrency(currency) ? null : CurrencyProblem;
    }

    /// <summary>The first bot setting an offered model cannot honor, or null when it can honor all of them.</summary>
    public static string? FindProblem(ModelSettings settings, ModelCatalogEntry known)
    {
        var can = known.EffectiveCapabilities;

        if (settings.MaxOutputTokens > can.MaxOutputTokens)
        {
            return $"{known.DisplayName} writes at most {can.MaxOutputTokens} tokens in one answer.";
        }

        if (settings.ReasoningEffort is { } effort
            && !can.ReasoningEfforts.Contains(effort, StringComparer.OrdinalIgnoreCase))
        {
            return can.ReasoningEfforts.Count == 0
                ? $"{known.DisplayName} has no reasoning effort to set."
                : $"{known.DisplayName} takes these reasoning efforts: {string.Join(", ", can.ReasoningEfforts)}.";
        }

        if (settings.WebSearch is not WebSearchMode.Off && !can.WebSearch)
        {
            return $"{known.DisplayName} has no built-in web search.";
        }

        return settings.StructuredOutput && !can.StructuredOutput
            ? $"{known.DisplayName} does not support structured output."
            : null;
    }

    /// <summary>
    /// The sentence for the first thing a conversation asks of a model that it cannot do, or null when it can do both.
    /// A null effort or web search follows the bot and asks nothing, an empty effort is the model's own default, and
    /// <c>off</c> is always accepted.
    /// </summary>
    public static string? FindProblem(string? reasoningEffort, string? webSearch, string name, ModelCapabilities can)
    {
        if (reasoningEffort is { Length: > 0 } effort
            && !can.ReasoningEfforts.Contains(effort, StringComparer.OrdinalIgnoreCase))
        {
            return can.ReasoningEfforts.Count == 0
                ? $"{name} has no reasoning effort to set."
                : $"{name} takes these reasoning efforts: {string.Join(", ", ModelEffortLevels.InOrder(can.ReasoningEfforts))}.";
        }

        return webSearch switch
        {
            null or "off" => null,
            "automatic" or "on" => can.WebSearch ? null : $"{name} has no built-in web search.",
            _ => WebSearchWordProblem,
        };
    }

    /// <summary>
    /// The bot's settings with the members the model cannot honor turned off: the ones
    /// <see cref="FindProblem(ModelSettings, ModelCatalogEntry)"/> refuses, cleared instead of refused. Used when a
    /// conversation answers on another connection, so one member a model lacks never rules the model out.
    /// </summary>
    public static ModelSettings WithoutUnsupported(ModelSettings settings, ModelCatalogEntry known)
    {
        var can = known.EffectiveCapabilities;
        var maxOutputIn = settings.MaxOutputTokens;
        var overflow = maxOutputIn is { } wanted && can.MaxOutputTokens is { } limit && wanted > limit;
        var effortFits = settings.ReasoningEffort is not { } effort
            || can.ReasoningEfforts.Contains(effort, StringComparer.OrdinalIgnoreCase);
        var webSearch = settings.WebSearch is not WebSearchMode.Off && !can.WebSearch ? WebSearchMode.Off : settings.WebSearch;
        return settings with
        {
            MaxOutputTokens = overflow ? null : maxOutputIn,
            ReasoningEffort = effortFits ? settings.ReasoningEffort : null,
            WebSearch = webSearch,
            StructuredOutput = settings.StructuredOutput && !can.StructuredOutput ? false : settings.StructuredOutput,
        };
    }

    /// <summary>
    /// The abilities as they are stored: efforts in lower case, an empty list meaning none set, and null when no
    /// member is set at all.
    /// </summary>
    public static ModelCapabilityOverrides? Normalize(ModelCapabilityOverrides abilities)
    {
        var tidy = abilities with
        {
            ReasoningEfforts = abilities.ReasoningEfforts is { Count: > 0 } requested ? [.. requested.Distinct()] : null,
        };

        return tidy.IsEmpty ? null : tidy;
    }

    #endregion

    #region Private Methods

    private static bool IsPrice(decimal? price) =>
        price is null || (price >= 0 && decimal.Round(price.Value, MaxPriceDecimals) == price);

    private static bool IsCurrency(string currency) =>
        currency.Length == FieldLimits.CurrencyCode && currency.All(char.IsAsciiLetter);

    #endregion
}
