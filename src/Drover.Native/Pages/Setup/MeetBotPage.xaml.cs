namespace Drover.Native.Pages;

/// <summary>Name the lead of the crew, choose its model, and open its conversation.</summary>
public sealed partial class MeetBotPage : Screen
{
    #region Constructors

    public MeetBotPage()
    {
        InitializeComponent();
        Model.PropertyChanged += (_, _) => Refresh();
        Refresh();
    }

    #endregion

    #region Properties

    public override string Title => "Create your first bot";

    public MeetBotViewModel Model { get; } = Make<MeetBotViewModel>();

    #endregion

    #region Private Methods

    protected override Task Opened(RouteMatch<Type> route) => Model.Open();

    private void Refresh()
    {
        Heading.Text = Model.Bot is null ? Title : "Your bot is ready";
        Form.Visibility = Model.Loaded && Model.LoadProblem is null && Model.Bot is null && Model.Connection is not null
            ? Visibility.Visible : Visibility.Collapsed;
        Models.Visibility = Model.Models.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
        Models.Options = [.. Model.Models.Select(entry => new SelectOption(entry.Model, entry.DisplayName))];
        ModelName.Visibility = Model.Models.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        ModelName.Hint = Model.ListProblem ?? "This endpoint does not list its models. Type the name it expects.";
        Create.IsEnabled = !Model.Busy;
        Create.Content = Model.Busy ? $"Creating {Model.ShownName}" : $"Create {Model.ShownName}";
        State.Content = ContentState();
        State.Visibility = State.Content is null ? Visibility.Collapsed : Visibility.Visible;
    }

    private UIElement? ContentState()
    {
        if (Model.LoadProblem is { } problem)
        {
            return new EmptyState { Title = "DroverHand could not load the models", Cause = problem, ActionLabel = "Try again", ActionCommand = Model.LoadCommand };
        }

        if (!Model.Loaded)
        {
            var note = Styles.Text("Asking the provider which models it has.", "DvTextSecondary");
            AutomationProperties.SetLiveSetting(note, AutomationLiveSetting.Polite);
            return note;
        }

        if (Model.Bot is { } bot)
        {
            var summary = new Grid { ColumnSpacing = Tokens.Number("DvSpace3") };
            summary.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            summary.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            summary.Children.Add(new Avatar
            {
                BotName = bot.Name,
                Hue = BotIdentity.Hue(bot.Id),
                Size = (int)Tokens.Number("DvAvatar48"),
                VerticalAlignment = VerticalAlignment.Center,
            });

            var details = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var model = Styles.Text(bot.Model, "DvTextMono");
            model.TextWrapping = TextWrapping.NoWrap;
            model.TextTrimming = TextTrimming.CharacterEllipsis;
            ToolTipService.SetToolTip(model, bot.Model);
            details.Children.Add(Styles.Text(bot.Name, "DvTextH2"));
            details.Children.Add(model);
            Grid.SetColumn(details, 1);
            summary.Children.Add(details);

            var result = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
            result.Children.Add(summary);
            result.Children.Add(Styles.Text("Bots you add and bots it creates work beneath it.", "DvTextSecondary"));
            result.Children.Add(new Link
            {
                Text = $"Talk to {bot.Name}",
                Address = Addresses.Talk(bot.Id),
                MinHeight = Targets.Minimum,
            });
            return result;
        }

        return Model.Connection is null
            ? new EmptyState { Title = "No model is connected", Cause = "A bot needs a model, and this space has none yet.", ActionLabel = "Connect a model", ActionHref = Addresses.SetupModel }
            : null;
    }

    private void Submit(object? sender, EventArgs args)
    {
        if (!Model.Busy && Model.Connection is not null)
        {
            Model.CreateCommand.Execute(null);
        }
    }

    #endregion
}
