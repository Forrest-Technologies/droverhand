namespace Drover.Native.Pages;

/// <summary>The Limits section of the bot editor: what one piece of this bot's work may use before the server stops it.</summary>
public sealed class LimitsSectionView : EditorPart
{
    #region Private Fields

    private readonly SpaceDefaultMark defaultMark;

    private readonly Field steps;

    private readonly Field tokens;

    private readonly Field delegations;

    private readonly Switch acceptsBotRequests;

    #endregion

    #region Constructors

    public LimitsSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        defaultMark = new SpaceDefaultMark(editor, BotDefaultChoices.Limits);
        Parts.Add(defaultMark);
        steps = DraftField(LimitsSectionFields.StepsLabel, (draft, value) => draft.MaxSteps = value);
        tokens = DraftField(LimitsSectionFields.TokensLabel, (draft, value) => draft.MaxTokens = value);
        delegations = DraftField(LimitsSectionFields.DelegationsLabel, (draft, value) => draft.MaxDelegations = value);
        var pair = new PairPanel();
        pair.Children.Add(steps);
        pair.Children.Add(tokens);
        pair.Children.Add(delegations);
        acceptsBotRequests = new Switch { Label = "Accept requests from other bots" }
            .OnChanged(Quiet, on => Editor.Edit(draft => draft.AcceptsBotRequests = on));
        Parts.Add(Styles.Text(LimitsSectionFields.Caption, "DvTextCaption"));
        Parts.Add(pair);
        Parts.Add(acceptsBotRequests);
        Parts.Add(Styles.Text(LimitsSectionFields.FallbackCaption, "DvTextCaption"));
    }

    #endregion

    #region Private Methods

    protected override void Update()
    {
        defaultMark.Show(Editor.FollowsDefault(BotDefaultChoices.Limits));
        var options = Editor.RunLimitOptions;
        (steps.Placeholder, steps.Hint) = (LimitsSectionFields.StepsPlaceholder(options), LimitsSectionFields.StepsHint(options));
        (tokens.Placeholder, tokens.Hint) = (LimitsSectionFields.Placeholder(options?.MaxTokens), LimitsSectionFields.TokensHint(options));
        (delegations.Placeholder, delegations.Hint) = (LimitsSectionFields.Placeholder(options?.MaxDelegations), LimitsSectionFields.DelegationsHint(options));
        steps.Show(Draft.MaxSteps);
        tokens.Show(Draft.MaxTokens);
        delegations.Show(Draft.MaxDelegations);
        acceptsBotRequests.Show(Draft.AcceptsBotRequests);
    }

    #endregion
}
