namespace Drover.Native.Session;

/// <summary>
/// Shows what is behind it only to a signed-in person. Anyone else is sent to sign in, or to setup on a new
/// server. Until it is known which, it shows the mark alone (<see cref="Splash"/>). A server that does not answer,
/// here or on the screen behind it, is said in words, with a way to try again.
/// </summary>
[Microsoft.UI.Xaml.Markup.ContentProperty(Name = nameof(Body))]
public sealed class SessionGate : Grid
{
    #region Private Fields

    private readonly SessionGateViewModel model = ActivatorUtilities.CreateInstance<SessionGateViewModel>(((App)Application.Current).Services);

    private UIElement? body;

    #endregion

    #region Constructors

    public SessionGate()
    {
        model.PropertyChanged += (_, _) => Show();
        Loaded += async (_, _) =>
        {
            model.Watch();
            await model.Check();
        };
        Unloaded += (_, _) => model.Unwatch();
        Show();
    }

    #endregion

    #region Properties

    /// <summary>What a signed-in person sees.</summary>
    public UIElement? Body
    {
        get => body;
        set
        {
            body = value;
            Show();
        }
    }

    #endregion

    #region Private Methods

    private void Show()
    {
        switch (model.State)
        {
            case GateState.SignedIn when body is not null:
                if (Children.Count == 1 && ReferenceEquals(Children[0], body))
                {
                    return;
                }

                Children.Clear();
                Children.Add(body);
                break;
            case GateState.Unreachable:
                Children.Clear();
                var column = new StackPanel { Spacing = Tokens.Number("DvSpace4") };
                column.Children.Add(new EmptyState
                {
                    Title = SessionGateViewModel.UnreachableTitle,
                    Cause = SessionGateViewModel.UnreachableCause,
                    ActionLabel = "Try again",
                    ActionCommand = model.TryAgainCommand,
                });
                column.Children.Add(new ServerChoice());
                Children.Add(Centered(column));
                break;
            default:
                if (Children.Count == 1 && Children[0] is Splash)
                {
                    return;
                }

                Children.Clear();
                Children.Add(new Splash());
                break;
        }
    }

    private static ScrollViewer Centered(FrameworkElement content)
    {
        content.MaxWidth = Tokens.Number("DvMeasure");
        return new()
        {
            Content = content,
            Padding = new(Tokens.Number("DvSpace4")),
            HorizontalContentAlignment = HorizontalAlignment.Center,
            VerticalContentAlignment = VerticalAlignment.Center,
            HorizontalScrollMode = ScrollMode.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            IsTabStop = false,
        };
    }

    #endregion
}
