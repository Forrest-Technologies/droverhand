namespace Drover.Native.Pages;

/// <summary>The Model section of the bot editor: which model the bot thinks with, and only the settings that model has.</summary>
public sealed class ModelSectionView : EditorPart
{
    #region Private Fields

    private readonly SpaceDefaultMark defaultMark;

    private readonly ModelTrigger trigger = new();

    private readonly ModelPicker picker = new();

    private readonly Select connection;

    private readonly TextBlock loading = BotParts.Hint(ModelSectionViewModel.LoadingModels);

    private readonly Field modelName;

    private readonly Button entryToggle;

    private readonly TextBlock unknown = BotParts.Hint(ModelSectionViewModel.UnknownModel);

    private readonly TextBlock readersNotKnown = BotParts.Hint(ModelSectionViewModel.ReadersNotKnown);

    private readonly TextBlock noReaders = BotParts.Hint(ModelSectionViewModel.NoReaders);

    private readonly Select reader;

    private readonly TextBlock readerHint = BotParts.Hint();

    private readonly StackPanel needsScreen;

    private readonly Switch structured;

    private readonly Field temperature;

    private readonly Field maxOutput;

    private bool pickerRequested;

    #endregion

    #region Constructors

    public ModelSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        defaultMark = new SpaceDefaultMark(editor, BotDefaultChoices.Model);
        Parts.Add(defaultMark);
        var part = editor.ModelPart;
        AutomationProperties.SetLiveSetting(loading, AutomationLiveSetting.Polite);
        AutomationProperties.SetLiveSetting(readersNotKnown, AutomationLiveSetting.Polite);
        connection = new Select { Label = ModelSectionViewModel.ConnectionLabel }.OnChanged(Quiet, async value => await part.ChooseConnection(value));
        modelName = new Field { Label = ModelSectionViewModel.ModelNameLabel }.OnChanged(Quiet, part.ChooseModel);
        entryToggle = BotParts.Action(string.Empty, part.ToggleModelEntry);
        reader = new Select { Label = ModelSectionViewModel.ReaderLabel }.OnChanged(Quiet, part.ChooseReader);
        needsScreen = BotParts.Column(
            "DvSpace2",
            BotParts.Hint(ModelSectionViewModel.NeedsScreen),
            BotParts.Action(ModelSectionViewModel.OpenSandbox, () => Editor.Toggle(BotEditorViewModel.SandboxSection, true)));
        structured = new Switch { Label = ModelSectionViewModel.StructuredOutputLabel }.OnChanged(Quiet, on => Editor.Edit(draft => draft.StructuredOutput = on));
        temperature = DraftField(
            ModelSectionViewModel.TemperatureLabel, (draft, value) => draft.Temperature = value, ModelSectionViewModel.LeftToModel, ModelSectionViewModel.TemperatureHint);
        maxOutput = DraftField(ModelSectionViewModel.MaxOutputLabel, (draft, value) => draft.MaxOutputTokens = value, ModelSectionViewModel.LeftToModel);
        var manage = new Link { Text = ModelSectionViewModel.ManageConnections, Address = ModelSectionViewModel.ManageConnectionsAddress, FontSize = Tokens.Number("DvText13") };
        trigger.Click += (_, _) => picker.Open(trigger.Button, part.Picker, ModelSectionViewModel.ModelLabel, FlyoutPlacementMode.BottomEdgeAlignedLeft);
        part.Picker.PropertyChanged += (_, _) => ShowTrigger();
        Beside(picker);
        var pair = new PairPanel();
        pair.Children.Add(temperature);
        pair.Children.Add(maxOutput);

        foreach (var child in new UIElement[]
        {
            trigger, connection, loading, modelName, entryToggle, manage, unknown, readersNotKnown, noReaders, reader, readerHint, needsScreen,
            structured, pair,
        })
        {
            Parts.Add(child);
        }
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        defaultMark.Show(Editor.FollowsDefault(BotDefaultChoices.Model));
        var part = Editor.ModelPart;
        var loaded = !part.LoadingShown;

        // The picker reads the models of every connection once, so the trigger can say the effort the bot has.
        if (!pickerRequested)
        {
            pickerRequested = true;
            _ = part.LoadPicker();
        }

        // A connection that lists no models, or a model typed by its ID, brings back the connection and the name of the model.
        var manual = loaded && !part.ModelChosenFromList;
        trigger.Shown(!manual);
        connection.Shown(manual);
        loading.Shown(!loaded);
        modelName.Shown(manual);
        ShowTrigger();

        if (manual)
        {
            connection.Show(part.ConnectionOptions, part.ConnectionValue);
        }

        modelName.Hint = part.ModelFieldHint;
        modelName.Show(Draft.Model);
        entryToggle.Shown(part.EntryToggleShown).Content = part.EntryToggleLabel;
        unknown.Shown(part.UnknownModelShown);
        ShowReader(part);
        structured.Shown(part.StructuredOutputShown).Show(Draft.StructuredOutput);
        temperature.Show(Draft.Temperature);
        maxOutput.Hint = part.MaxOutputHint;
        maxOutput.Show(Draft.MaxOutputTokens);
    }

    // The trigger says what the picker says: the model and its effort, and the connection the model is on.
    private void ShowTrigger()
    {
        if (Editor.Draft is null)
        {
            return;
        }

        var part = Editor.ModelPart;
        var name = part.ConnectionOptions.FirstOrDefault(option => option.Value == part.ConnectionValue)?.Label ?? string.Empty;
        // Where no model is offered or the models could not be read, the bot's model is still the one it has, named by its ID.
        var label = part.Picker.ChipLabel;
        if (label.Length == 0 && part.Picker.State is ModelPickerState.Empty or ModelPickerState.Failed)
        {
            label = Draft.Model;
        }

        trigger.Show(label, name);
    }

    // A model that cannot see images uses a screen through another model that reads it, with the centre of each thing to click.
    private void ShowReader(ModelSectionViewModel part)
    {
        var shows = part.ReaderShown ? part.ReaderShows : (ReaderShows?)null;
        readersNotKnown.Shown(shows is ReaderShows.NotKnown);
        noReaders.Shown(shows is ReaderShows.NoneToChoose);
        reader.Shown(shows is ReaderShows.Choice);
        readerHint.Shown(shows is ReaderShows.Choice);
        needsScreen.Shown(shows is ReaderShows.Choice && part.NeedsScreenShown);

        if (shows is ReaderShows.Choice)
        {
            reader.Show(part.ReaderOptions, part.ReaderValue);
            readerHint.Show(part.ReaderHint);
        }
    }

    #endregion
}
