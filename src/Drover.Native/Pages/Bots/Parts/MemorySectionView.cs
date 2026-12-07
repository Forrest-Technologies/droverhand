namespace Drover.Native.Pages;

/// <summary>The Memory section of the bot editor.</summary>
public sealed class MemorySectionView : EditorPart
{
    #region Private Fields

    private readonly SpaceDefaultMark defaultMark;

    private readonly Switch remember;

    private readonly Switch initiative;

    private readonly Select compaction;

    private readonly Select start;

    private readonly TextBlock startHint = BotParts.Hint();

    private readonly PairPanel numbers = new();

    private readonly Field compactAt;

    private readonly Field keepRecent;

    #endregion

    #region Constructors

    public MemorySectionView(BotEditorViewModel editor)
        : base(editor)
    {
        defaultMark = new SpaceDefaultMark(editor, BotDefaultChoices.Memory);
        Parts.Add(defaultMark);
        remember = new Switch { Label = MemorySectionFields.RememberLabel }.OnChanged(Quiet, on => Editor.Edit(draft => draft.MemoryEnabled = on));
        initiative = new Switch
        {
            Label = "Allow initiative",
            About = "Owners and admins can turn initiative off for this bot for everyone.",
        }.OnChanged(Quiet, on => Editor.Edit(draft => draft.InitiativeAllowed = on));
        compaction = new Select { Label = MemorySectionFields.CompactionLabel }.OnChanged(Quiet, value => Editor.Edit(draft => draft.Compaction = value));
        start = new Select { Label = MemorySectionFields.CompactAtLabel }.OnChanged(Quiet, value => Editor.Edit(draft => MemorySectionFields.ChooseStart(draft, value)));
        compactAt = DraftField(MemorySectionFields.CompactAtTokensLabel, (draft, value) => draft.CompactAtTokens = value);
        keepRecent = DraftField(MemorySectionFields.KeepRecentLabel, (draft, value) => draft.KeepRecentMessages = value, MemorySectionFields.KeepRecentPlaceholder);
        numbers.Children.Add(compactAt);
        numbers.Children.Add(keepRecent);
        Parts.Add(new StatusNote { Text = MemorySectionFields.Note });
        Parts.Add(initiative);
        Parts.Add(remember);
        Parts.Add(compaction);
        Parts.Add(start);
        Parts.Add(startHint);
        Parts.Add(numbers);
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        defaultMark.Show(Editor.FollowsDefault(BotDefaultChoices.Memory));
        var model = Editor.Models?.FirstOrDefault(entry => entry.Model == Draft.Model)?.Capabilities;
        var hint = MemorySectionFields.StartHint(Draft, model);

        remember.Show(Draft.MemoryEnabled);
        initiative.Show(Draft.InitiativeAllowed);
        compaction.Show(MemorySectionFields.Strategies, Draft.Compaction);
        start.Show(MemorySectionFields.StartChoices(Draft), MemorySectionFields.StartChoice(Draft));
        startHint.Text = hint;
        startHint.Shown(hint.Length > 0);
        compactAt.Shown(Draft.CompactByTokens);
        compactAt.Placeholder = BotSummaries.Count(Draft.DefaultCompactionTokens(model));
        compactAt.Show(Draft.CompactAtTokens);
        keepRecent.Hint = MemorySectionFields.KeepRecentHint(Draft);
        keepRecent.Show(Draft.KeepRecentMessages);
    }

    #endregion
}
