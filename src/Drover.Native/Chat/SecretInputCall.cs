namespace Drover.Native.Chat;

/// <summary>
/// A masked value for one sandbox screen target. The value is read from the control for one request and is never
/// copied to a view model or saved state.
/// </summary>
public sealed class SecretInputCall : Grid
{
    #region Private Fields

    private readonly SecretInputCallViewModel model = new();

    private readonly Batch batch;

    private readonly Facet frame = new();

    private readonly TextBlock title = Styles.Text(null);

    private readonly TextBlock botLabel = Styles.Text(null);

    private readonly TextBlock window = Styles.Text(null);

    private readonly TextBlock origin = Styles.Text(null);

    private readonly TextBlock siteNotice = Pieces.Quiet(null);

    private readonly SecretInputPicture picture = new();

    private readonly Control input = MakeInput();

    private readonly TextBlock warning = Pieces.Quiet(null);

    private readonly Button reveal = new() { Content = "Show", Kind = ButtonKind.Quiet };

    private readonly Button send = new() { Content = "Type it in" };

    private readonly Button cancel = new() { Content = "Cancel", Kind = ButtonKind.Quiet };

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private int targetX;

    private int targetY;

    private bool loaded;

    private bool masked = true;

    private bool secure;

    #endregion

    #region Constructors

    public SecretInputCall()
    {
        batch = new(this, Apply, Draw);
        title.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightHeading"];
        AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level3);

        window.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        picture.TargetChanged += (x, y) =>
        {
            (targetX, targetY) = (x, y);
            picture.Show(
                model.Card?.Screenshot,
                (targetX, targetY),
                model.Card?.Width ?? 1024,
                model.Card?.Height ?? 768);
        };
        reveal.Click += (_, _) => ToggleReveal();
        send.Click += Send;
        cancel.Click += async (_, _) => await Cancel();
        SetInputName();
        UpdateReveal();

        var actions = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        actions.Children.Add(reveal);
        actions.Children.Add(send);
        actions.Children.Add(cancel);
        var column = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        column.Children.Add(title);
        column.Children.Add(botLabel);
        column.Children.Add(window);
        column.Children.Add(origin);
        column.Children.Add(siteNotice);
        column.Children.Add(picture);
        column.Children.Add(input);
        column.Children.Add(warning);
        column.Children.Add(actions);
        column.Children.Add(problem);

        frame.Role = FacetRole.Frame;
        frame.Padding = new(Tokens.Number("DvSpace4"));
        frame.Children.Add(column);
        AutomationProperties.SetLabeledBy(frame, title);
        Children.Add(frame);

        Loaded += async (_, _) =>
        {
            ResetMask();
            SetSecure(open: true);
            PlatformFields.Name("Secret value", "new-password");
            loaded = true;
            await model.Load();
        };
        Unloaded += (_, _) =>
        {
            ResetMask();
            ClearInput();
            PlatformFields.Name("Secret value", null);
            SetSecure(open: false);
            loaded = false;
        };
        model.PropertyChanged += (_, _) => batch.Draw();
        this.WhenShownOrRethemed(batch.Draw);
    }

    #endregion

    #region Properties

    public static readonly DependencyProperty SecretProperty =
        Dp.Register<SecretInputCall, SecretInput?>(nameof(Secret), null, call => call.batch.Values());

    public static readonly DependencyProperty BotNameProperty =
        Dp.Register<SecretInputCall, string>(nameof(BotName), string.Empty, call => call.batch.Values());

    public static readonly DependencyProperty BotIdProperty =
        Dp.Register<SecretInputCall, Guid>(nameof(BotId), Guid.Empty, call => call.batch.Values());

    public static readonly DependencyProperty TakeoversProperty =
        Dp.Register<SecretInputCall, ScreenTakeovers?>(nameof(Takeovers), null, call => call.batch.Values());

    public SecretInput? Secret
    {
        get => (SecretInput?)GetValue(SecretProperty);
        set => SetValue(SecretProperty, value);
    }

    public string BotName
    {
        get => (string)GetValue(BotNameProperty);
        set => SetValue(BotNameProperty, value);
    }

    public Guid BotId
    {
        get => (Guid)GetValue(BotIdProperty);
        set => SetValue(BotIdProperty, value);
    }

    public ScreenTakeovers? Takeovers
    {
        get => (ScreenTakeovers?)GetValue(TakeoversProperty);
        set => SetValue(TakeoversProperty, value);
    }

    #endregion

    #region Private Methods

    private void Apply()
    {
        if (Secret is { } secret && Takeovers is { } takeovers)
        {
            (model.Secret, model.BotId, model.BotName, model.Takeovers) = (secret, BotId, BotName, takeovers);
            targetX = model.Card?.X ?? secret.X;
            targetY = model.Card?.Y ?? secret.Y;
        }
    }

    private void Draw()
    {
        if (Secret is null || Takeovers is null)
        {
            Visibility = Visibility.Collapsed;
            return;
        }

        Visibility = Visibility.Visible;
        title.Text = model.Secret.Phase switch
        {
            SecretInputPhase.Typed => "The value was typed on the screen",
            SecretInputPhase.NotTyped => "The value was not typed",
            _ => $"{model.BotName} needs a value typed on the screen",
        };
        AutomationProperties.SetName(frame, title.Text);
        botLabel.Text = $"{model.BotName}: {model.Secret.Label}";
        botLabel.Visibility = input.Visibility = warning.Visibility =
            model.Secret.Phase is SecretInputPhase.Asked ? Visibility.Visible : Visibility.Collapsed;
        window.Text = model.SiteTitle;
        origin.Text = model.SiteOrigin;
        siteNotice.Text = SecretInputCallViewModel.Unchecked;
        warning.Text = model.Warning;
        problem.Text = model.Problem;
        send.IsEnabled = cancel.IsEnabled = !model.Sending && model.Card is not null;
        reveal.IsEnabled = send.IsEnabled;
        reveal.Visibility = input.Visibility;
        send.Visibility = cancel.Visibility =
            model.Secret.Phase is SecretInputPhase.Asked ? Visibility.Visible : Visibility.Collapsed;
        picture.Visibility = model.Card is null ? Visibility.Collapsed : Visibility.Visible;
        picture.Show(model.Card?.Screenshot, (targetX, targetY), model.Card?.Width ?? 1024, model.Card?.Height ?? 768);
        DescribeInput(!model.Sending);

        if (model.Card is { Submit: true })
        {
            siteNotice.Text = $"{SecretInputCallViewModel.Unchecked} Will press Enter after typing.";
        }

        if (loaded && model.Secret.Phase is not SecretInputPhase.Asked)
        {
            ResetMask();
            ClearInput();
            SetSecure(open: false);
        }
    }

    private async void Send(object sender, RoutedEventArgs args)
    {
        var value = ReadInput();
        ResetMask();
        ClearInput();
        await model.Send(value, targetX, targetY);
    }

    private async Task Cancel()
    {
        ResetMask();
        ClearInput();
        await model.Cancel();
    }

    private void ToggleReveal()
    {
        masked = !masked;
        ApplyMask();
        UpdateReveal();
    }

    private void ResetMask()
    {
        masked = true;
        ApplyMask();
        UpdateReveal();
    }

    private void ApplyMask()
    {
#if ANDROID
        if (input is AndroidTextEditor editor)
        {
            editor.SetMasked(masked);
        }
#else
        if (input is PasswordBox box)
        {
            box.PasswordRevealMode = masked ? PasswordRevealMode.Hidden : PasswordRevealMode.Visible;
        }
#endif
    }

    private void UpdateReveal()
    {
        reveal.Content = masked ? "Show" : "Hide";
        AutomationProperties.SetName(reveal, masked ? "Show the secret value" : "Hide the secret value");
    }

#if ANDROID
    private static AndroidTextEditor MakeInput()
#else
    private static PasswordBox MakeInput()
#endif
    {
#if ANDROID
        var editor = new AndroidTextEditor(
            Android.Text.InputTypes.ClassText | Android.Text.InputTypes.TextVariationPassword);
        editor.ExcludeFromSaveAndAutofill();
        return editor;
#else
        return new PasswordBox
        {
            Template = (ControlTemplate)Styles.Dictionary["DvPasswordBoxTemplate"],
            InputScope = new InputScope { Names = { new InputScopeName(InputScopeNameValue.Password) } },
        };
#endif
    }

    private void SetInputName()
    {
        AutomationProperties.SetAutomationId(input, "SecretInputField");
#if ANDROID
        if (input is AndroidTextEditor editor)
        {
            editor.Describe("Secret value", true, Tokens.Color(this, "DvText"), FieldLimits.TypedText);
        }
#else
        AutomationProperties.SetName(input, "Secret value");
#endif
    }

    private void DescribeInput(bool enabled)
    {
        input.IsEnabled = enabled;
#if ANDROID
        if (input is AndroidTextEditor editor)
        {
            editor.Describe("Secret value", enabled, Tokens.Color(this, "DvText"), FieldLimits.TypedText);
        }
#endif
    }

    private string ReadInput() => input switch
    {
        PasswordBox box => box.Password,
#if ANDROID
        AndroidTextEditor editor => editor.Text,
#endif
        _ => string.Empty,
    };

    private void ClearInput()
    {
        switch (input)
        {
            case PasswordBox box:
                box.Password = string.Empty;
                break;
#if ANDROID
            case AndroidTextEditor editor:
                editor.Text = string.Empty;
                break;
#endif
        }
    }

    private void SetSecure(bool open)
    {
        if (secure == open)
        {
            return;
        }

        secure = open;
#if ANDROID
        MainActivity.SetSecretCardOpen(open);
#endif
    }

    #endregion
}

/// <summary>The server's screenshot with one target ring that the person can move.</summary>
internal sealed class SecretInputPicture : Grid
{
    #region Private Fields

    private readonly PictureLayer layer = new();

    private int screenWidth = 1024;

    private int screenHeight = 768;

    #endregion

    #region Constructors

    public SecretInputPicture()
    {
        Children.Add(layer);
        PointerPressed += OnPressed;
        AutomationProperties.SetName(this, "Screen target. Tap to move where the value will be typed.");
        IsTabStop = true;
    }

    #endregion

    #region Properties

    public event Action<int, int>? TargetChanged;

    #endregion

    #region Public Methods

    public void Show(byte[]? png, (int X, int Y)? target, int width, int height)
    {
        (screenWidth, screenHeight) = (width, height);
        layer.Show(png, target, width, height, 1);
    }

    #endregion

    #region Layout

    protected override Size MeasureOverride(Size availableSize)
    {
        var width = double.IsInfinity(availableSize.Width) ? 320 : availableSize.Width;
        var size = new Size(width, width * 0.75);
        base.MeasureOverride(size);
        return size;
    }

    #endregion

    #region Private Methods

    private void OnPressed(object sender, PointerRoutedEventArgs pointer)
    {
        var point = pointer.GetCurrentPoint(this);
        var x = (int)Math.Clamp(point.Position.X / ActualWidth * screenWidth, 0, screenWidth - 1);
        var y = (int)Math.Clamp(point.Position.Y / ActualHeight * screenHeight, 0, screenHeight - 1);
        TargetChanged?.Invoke(x, y);
    }

    #endregion
}
