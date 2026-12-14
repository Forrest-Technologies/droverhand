namespace Drover.Native.Pages;

/// <summary>The key and connection status for one live avatar provider.</summary>
internal sealed class AvatarConnectionView : Grid
{
    #region Private Fields

    private readonly AvatarConnectionViewModel model;

    private readonly string provider;

    private readonly Disclosure disclosure = new() { Dense = true };

    private readonly Field key = new()
    {
        Type = "password",
        Hint = "Stored encrypted for this space.",
        MaxLength = FieldLimits.AvatarApiKey,
    };

    private readonly StackPanel setup = PageParts.Column();

    private readonly Button save = new();

    private readonly Button disconnect = new() { Kind = ButtonKind.Danger };

    private readonly Button retry = new() { HorizontalAlignment = HorizontalAlignment.Left };

    private readonly StatusNote loading = new();

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    #endregion

    #region Constructors

    public AvatarConnectionView(AvatarConnectionViewModel model, string provider, string dashboardUrl, string? price = null)
    {
        this.model = model;
        this.provider = provider;
        disclosure.Title = $"{provider} live avatars";
        key.Label = $"{provider} API key";
        disconnect.Content = $"Disconnect {provider}";
        retry.Content = $"Retry {provider} connection";
        if (price is not null)
        {
            var billing = Styles.Text(price, "DvTextSecondary");
            billing.TextWrapping = TextWrapping.Wrap;
            setup.Children.Add(billing);
        }

        setup.Children.Add(new Link
        {
            Text = $"Open {provider} dashboard for your API key",
            Address = dashboardUrl,
            OpensBeside = true,
            MinHeight = Targets.Minimum,
        });
        disclosure.Body = PageParts.Column(setup, key, PageParts.Row(save, disconnect), loading, problem, retry);
        Children.Add(disclosure);
        disclosure.RegisterPropertyChangedCallback(Disclosure.OpenProperty, async (_, _) =>
        {
            if (disclosure.Open)
            {
                await model.Load();
            }
            else
            {
                key.Value = string.Empty;
            }
        });
        key.RegisterPropertyChangedCallback(Field.ValueProperty, (_, _) => Show());
        save.Click += async (_, _) => await SaveKey();
        retry.Click += async (_, _) => await model.Load();
        disconnect.Click += async (_, _) => await model.Disconnect();
        model.PropertyChanged += (_, _) => Show();
        Show();
    }

    #endregion

    #region Private Methods

    private async Task SaveKey()
    {
        var value = key.ReadValue();
        if (!string.IsNullOrWhiteSpace(value) && await model.Save(value))
        {
            key.Value = string.Empty;
        }
    }

    private void Show()
    {
        var settings = model.Settings;
        var enabled = settings is { Available: true };
        disclosure.Summary = settings switch
        {
            { Available: false } => "Disabled on this server",
            { Connected: true } => "Connected",
            { Available: true } => "Connect an account",
            _ => null,
        };
        setup.Visibility = key.Visibility = save.Visibility = Shown(enabled);
        key.Disabled = model.Busy;
        save.Content = settings is { Connected: true } ? "Replace key" : $"Connect {provider}";
        save.IsEnabled = !model.Busy && !string.IsNullOrWhiteSpace(key.Value);
        disconnect.Visibility = Shown(settings is { Connected: true });
        disconnect.IsEnabled = !model.Busy;
        loading.Text = settings is null && model.Busy ? $"Loading {provider} connection." : null;
        problem.Text = model.Problem
            ?? (settings is { Available: false } ? "Live avatars are disabled on this server." : null);
        retry.Visibility = Shown(settings is null && model.Problem is not null);
        retry.IsEnabled = !model.Busy;
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
