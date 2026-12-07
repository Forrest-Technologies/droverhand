namespace Drover.Native.Pages;

/// <summary>The Rules section of the bot editor: the bot's rules, after the ones it inherits, in a <see cref="RulesPanel"/>.</summary>
public sealed class RulesSectionView : EditorPart
{
    #region Private Fields

    private readonly RulesPanel panel;

    #endregion

    #region Constructors

    public RulesSectionView(BotEditorViewModel editor)
        : base(editor)
    {
        panel = new RulesPanel(editor.RulesPart, editor.Notify);
        Parts.Add(panel);
    }

    #endregion

    #region Private Methods

    protected override void Update() => panel.Show();

    #endregion
}
