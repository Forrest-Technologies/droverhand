namespace Drover.Presentation.ViewModels.Chat;

/// <summary>One model the conversation may choose, with the connection that routes it and its provider group.</summary>
public sealed record ModelOption(string Value, string Label, Guid? ConnectionId = null, string? ProviderName = null)
{
    #region Properties

    public string? Provider => ProviderName
        ?? (Value.IndexOf('/') is var separator && separator > 0 ? Value[..separator] : null);

    public string Key => $"{ConnectionId?.ToString() ?? "default"}:{Value}";

    #endregion
}
