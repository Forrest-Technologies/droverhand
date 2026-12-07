namespace Drover.Presentation.ViewModels.Chat;

public sealed class SecretInputCallViewModel : ObservableObject
{
    #region Private Fields

    private const string WarningLead = "It goes straight to the screen, not into the chat.";

    private const string WarningRisk = "The bot controls this computer and may be able to read what you type.";

    #endregion

    #region Properties

    public SecretInput Secret { get; set; } = null!;

    public string BotName { get; set; } = string.Empty;

    public Guid BotId { get; set; }

    public ScreenTakeovers Takeovers { get; set; } = null!;

    public SecretInputCard? Card { get; private set; }

    public bool Loading { get; private set; }

    public bool Sending { get; private set; }

    public string? Problem { get; private set; }

    public string Warning => $"{WarningLead} {WarningRisk}";

    public string SiteTitle => $"Title set by the page: {Card?.WindowTitle}";

    public string SiteOrigin => Card?.Origin is { } origin
        ? $"Site: {origin}"
        : "The site's address could not be read.";

    public static string Unchecked => "Drover did not check the site.";

    #endregion

    #region Public Methods

    public async Task<string?> Load()
    {
        if (Loading || Sending || Card is not null || Secret.Phase is not SecretInputPhase.Asked
            || Takeovers.LoadSecretInput is null)
        {
            return Problem;
        }

        Loading = true;
        Problem = null;
        OnPropertyChanged(string.Empty);
        try
        {
            Card = await Takeovers.LoadSecretInput(BotId, Secret.ToolCallId);
        }
        catch (Exception exception) when (Failures.IsReportable(exception))
        {
            return Problem = Failures.Sentence(exception);
        }
        finally
        {
            Loading = false;
            OnPropertyChanged(string.Empty);
        }

        return Problem;
    }

    public async Task<string?> Send(string value, int x, int y)
    {
        if (Sending || Takeovers.SendSecretInput is null)
        {
            return Problem;
        }

        Sending = true;
        Problem = null;
        OnPropertyChanged(string.Empty);
        try
        {
            Problem = await Takeovers.SendSecretInput(BotId, Secret.ToolCallId, value, x, y);
        }
        finally
        {
            Sending = false;
            OnPropertyChanged(string.Empty);
        }

        return Problem;
    }

    public async Task Cancel()
    {
        if (Sending || Takeovers.CancelSecretInput is null)
        {
            return;
        }

        Sending = true;
        Problem = null;
        OnPropertyChanged(string.Empty);
        try
        {
            Problem = await Takeovers.CancelSecretInput(Secret.ToolCallId);
        }
        finally
        {
            Sending = false;
            OnPropertyChanged(string.Empty);
        }
    }

    #endregion
}
