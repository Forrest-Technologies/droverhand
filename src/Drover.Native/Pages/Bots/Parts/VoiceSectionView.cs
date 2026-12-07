namespace Drover.Native.Pages;

/// <summary>
/// The Voice section of the bot editor: the model and voice that read this bot's replies aloud and that hold a live
/// call with it, each left on the space's voice until a person picks one.
/// </summary>
public sealed class VoiceSectionView : EditorPart
{
    #region Private Fields

    private readonly SpaceDefaultMark defaultMark;

    private readonly TextBlock waiting = BotParts.Hint();

    private readonly StatusNote failed = new() { Kind = NoteKind.Danger };

    private readonly Button retry;

    private readonly StatusNote nothing = new() { Text = VoiceWords.NeedsModel };

    private readonly Link connect = new() { Text = VoiceWords.ConnectOne, Address = Addresses.Models };

    private readonly Dictionary<VoiceSlot, (Grid Row, Select Model, Select Voice, IconButton Sample)> rows = [];

    #endregion

    #region Constructors

    public VoiceSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        defaultMark = new SpaceDefaultMark(editor, BotDefaultChoices.Voice);
        Parts.Add(defaultMark);
        var part = editor.VoicePart;
        waiting.Text = VoiceWords.BotVoiceLoading;
        retry = BotParts.Action(BotEditorViewModel.TryAgain, async () => await part.Load());
        Parts.Add(new StatusNote { Text = VoiceWords.BotVoiceNote });
        Parts.Add(new Link { Text = VoiceWords.SpaceVoiceSettings, Address = Addresses.Voice });
        Parts.Add(waiting);
        Parts.Add(failed);
        Parts.Add(retry);
        Parts.Add(nothing);
        Parts.Add(connect);

        foreach (var slot in (VoiceSlot[])[VoiceSlot.Speak, VoiceSlot.Live])
        {
            var model = new Select().OnChanged(Quiet, async value => await part.ChooseModel(slot, value));
            var voice = new Select().OnChanged(Quiet, value => part.ChooseVoice(slot, value));
            var sample = new IconButton { Icon = IconName.Play, Label = part.SampleLabel(slot), VerticalAlignment = VerticalAlignment.Bottom };
            sample.Click += async (_, _) => await part.PlaySample(slot);
            AutomationProperties.SetAutomationId(model, $"BotVoice{slot}Model");
            AutomationProperties.SetAutomationId(voice, $"BotVoice{slot}Voice");
            AutomationProperties.SetAutomationId(sample, $"BotVoice{slot}Sample");

            // The button that plays a sample sits at the end of the voice's line, or of the model's when the model
            // offers no voices to choose from.
            var row = new Grid { ColumnSpacing = Tokens.Number("DvSpace2") };
            row.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            row.RowDefinitions.Add(new() { Height = GridLength.Auto });
            row.RowDefinitions.Add(new() { Height = GridLength.Auto });
            Grid.SetRow(voice, 1);
            Grid.SetColumn(sample, 1);
            row.Children.Add(model);
            row.Children.Add(voice);
            row.Children.Add(sample);
            rows[slot] = (row, model, voice, sample);
            Parts.Add(row);
        }
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        defaultMark.Show(Editor.FollowsDefault(BotDefaultChoices.Voice));
        var part = Editor.VoicePart;
        waiting.Shown(part.Loading);
        failed.Text = part.LoadProblem;
        failed.Shown(part.LoadProblem is not null);
        retry.Shown(part.LoadProblem is not null);
        nothing.Shown(part.NothingToChoose);
        connect.Shown(part.NothingToChoose);
        var shown = part.Rows;

        foreach (var (slot, (row, model, voice, sample)) in rows)
        {
            var wanted = shown.FirstOrDefault(candidate => candidate.Slot == slot);
            row.Shown(wanted is not null);

            if (wanted is null)
            {
                continue;
            }

            model.Label = wanted.Title;
            model.Show(wanted.Models, wanted.Model);
            voice.Label = wanted.VoiceTitle;
            voice.Show(wanted.Voices, wanted.Voice);
            voice.Shown(wanted.Voices.Count > 0);
            Grid.SetRow(sample, wanted.Voices.Count > 0 ? 1 : 0);
            Grid.SetColumnSpan(model, wanted.Voices.Count > 0 ? 2 : 1);
            row.RowSpacing = wanted.Voices.Count > 0 ? Tokens.Number("DvSpace2") : 0;
            sample.Shown(wanted.CanSample);
            sample.Icon = part.SamplePlaying(slot) ? IconName.Stop : IconName.Play;
            sample.Label = part.SampleLabel(slot);
        }
    }

    #endregion
}
