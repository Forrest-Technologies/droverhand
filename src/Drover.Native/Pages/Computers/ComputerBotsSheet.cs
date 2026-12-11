namespace Drover.Native.Pages;

/// <summary>
/// The sheet that chooses which bots may use one computer. Its job: let a person keep a computer to the bots they pick.
/// One switch says every bot or only those ticked; with it on, the space's bots are listed by name to tick, found by
/// typing, a page at a time. Nothing reaches the server until Save; closing the sheet drops the draft.
/// </summary>
internal sealed class ComputerBotsSheet : StackPanel
{
    #region Private Fields

    private readonly ComputersViewModel model;

    private readonly Sheet sheet;

    private readonly Switch onlyChosen = new() { Label = ComputersViewModel.OnlyChosenSwitchWords };

    private readonly TextBlock sentence = BotParts.Hint();

    private readonly StackPanel choosing = new() { Spacing = Tokens.Number("DvSpace2") };

    private readonly SearchBox search = new() { Label = ComputersViewModel.FindBotLabel };

    private readonly TextBlock loading = BotParts.Hint(ComputersViewModel.BotsLoadingWords);

    private readonly TextBlock none = BotParts.Hint();

    private readonly StatusNote problem = new() { Kind = NoteKind.Danger };

    private readonly Button retry = new() { Content = ComputersViewModel.TryAgainWords, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly StackPanel rows = new();

    private readonly ArrowKeyZone keys = new() { Label = ComputersViewModel.ChooseBotsWords };

    private readonly Button earlier = new() { Content = ComputersViewModel.EarlierBotsWords, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly Button later = new() { Content = ComputersViewModel.MoreBotsWords, Kind = ButtonKind.Quiet, HorizontalAlignment = HorizontalAlignment.Left };

    private readonly Button cancel = new() { Content = ComputersViewModel.CancelBotsWords, Kind = ButtonKind.Quiet };

    private readonly Button save = new() { Content = ComputersViewModel.SaveBotsWords, Kind = ButtonKind.Primary };

    // A space may hold a thousand bots, so a page of them is drawn and the rest is a step away.
    private readonly ListWindow<BotChoiceRow> window = new(choice => choice.Id.ToString()) { Page = 40, Most = 40, Step = 20 };

    private string? searched;

    private bool showing;

    #endregion

    #region Constructors

    public ComputerBotsSheet(ComputersViewModel model)
    {
        this.model = model;

        AutomationProperties.SetAutomationId(onlyChosen, "OnlyChosenBotsSwitch");
        onlyChosen.OnChanged(() => showing, model.SetOnlyChosenBots);
        search.ValueChanged += (_, _) =>
        {
            if (!showing)
            {
                model.BotQuery = search.Value;
            }
        };
        earlier.Click += (_, _) =>
        {
            window.ShowEarlier();
            Draw();
        };
        later.Click += (_, _) =>
        {
            window.ShowLater();
            Draw();
        };
        AutomationProperties.SetName(retry, ComputersViewModel.TryAgainWords);
        retry.Click += async (_, _) => await model.RetryBots();
        AutomationProperties.SetName(cancel, ComputersViewModel.CancelBotsWords);
        cancel.Click += (_, _) => model.CloseBots();
        AutomationProperties.SetName(save, ComputersViewModel.SaveBotsWords);
        AutomationProperties.SetAutomationId(save, "SaveComputerBotsButton");
        save.Click += async (_, _) => await model.SaveBots();

        keys.MovesVertically = true;
        keys.Items = BotParts.Column(null, earlier, rows, later);
        choosing.Children.Add(search);
        choosing.Children.Add(loading);
        choosing.Children.Add(none);
        choosing.Children.Add(keys);

        sheet = new Sheet
        {
            InitialFocus = onlyChosen,
            Body = PageParts.SheetBody(onlyChosen, sentence, choosing, problem, retry),
            Actions = PageParts.Row(cancel, save),
        };
        AutomationProperties.SetAutomationId(sheet, "ComputerBotsSheet");
        sheet.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) =>
        {
            if (!showing && !sheet.Open && model.BotsOpen)
            {
                model.CloseBots();
            }
        });

        Children.Add(sheet);
    }

    #endregion

    #region Public Methods

    public void Show()
    {
        showing = true;

        try
        {
            if (!model.BotsOpen)
            {
                searched = null;
                window.Show([]);
                sheet.Open = false;
                return;
            }

            sheet.Title = model.BotsSheetTitleWords;
            onlyChosen.Show(model.OnlyChosenDraft);
            sentence.Show(model.BotsSentence);
            choosing.Shown(model.OnlyChosenDraft);
            search.Value = model.BotQuery;
            loading.Shown(model.BotsLoading);
            none.Show(model.NoBots ? ComputersViewModel.NoBotsWords : ComputersViewModel.NoBotFoundWords);
            none.Shown(!model.BotsLoading && model.BotChoices.Count == 0 && model.BotsProblem is null);
            problem.Show(model.BotsProblem);
            retry.Shown(model.BotsLoadFailed);
            save.IsEnabled = model.CanSaveBots;

            // A new search starts from the top of what it found; the same list keeps its place.
            var choices = model.BotChoices;
            var fresh = searched != model.BotQuery;
            searched = model.BotQuery;

            if (fresh)
            {
                window.Show([]);
            }

            window.Show(choices);

            if (fresh && choices.Count > 0)
            {
                window.Reach(choices[0].Id.ToString());
            }

            Draw();
            sheet.Open = true;
        }
        finally
        {
            showing = false;
        }
    }

    #endregion

    #region Private Methods

    private void Draw()
    {
        earlier.Shown(window.Earlier > 0);
        later.Shown(window.Later > 0);
        Keyed.Sync(rows, window.Shown, choice => choice.Id.ToString(), Row, Mark);
    }

    private ChoiceRow Row(BotChoiceRow choice)
    {
        var row = new ChoiceRow(choice.Name, multiple: true);
        row.Chosen += () => model.SetBotChosen(choice.Id, !row.Selected);
        return row;
    }

    private void Mark(ChoiceRow row, BotChoiceRow choice) => row.Selected = choice.Chosen;

    #endregion
}
