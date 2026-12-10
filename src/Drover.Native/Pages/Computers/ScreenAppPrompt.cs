namespace Drover.Native.Pages;

/// <summary>
/// Asks the person, wherever in the app they are, whether a bot may use an app on this computer's screen: the
/// question, what the two ways of allowing mean, and the three answers. The shell holds it over every screen.
/// Escape, Back or the Close button allow nothing, and the app asks again at the bot's next use of it.
/// </summary>
public sealed class ScreenAppPrompt : Grid
{
    #region Private Fields

    private readonly ScreenAppPromptViewModel model;

    private readonly Dialog dialog;

    private readonly Button dontAllow = new() { Content = ScreenAppPromptViewModel.DontAllowWords, HorizontalAlignment = HorizontalAlignment.Stretch };

    private readonly Button alwaysAllow = new() { HorizontalAlignment = HorizontalAlignment.Stretch };

    private readonly Button allowOnce = new()
    {
        Content = ScreenAppPromptViewModel.AllowOnceWords,
        Kind = ButtonKind.Primary,
        HorizontalAlignment = HorizontalAlignment.Stretch,
    };

    private Guid? shown;

    #endregion

    #region Constructors

    public ScreenAppPrompt(ScreenAppPromptViewModel model)
    {
        this.model = model;

        // The focus starts on the answer that allows nothing, so a key meant for another screen lets no bot in.
        dialog = new() { InitialFocus = dontAllow };
        AutomationProperties.SetAutomationId(dontAllow, "ScreenAppDontAllow");
        AutomationProperties.SetAutomationId(alwaysAllow, "ScreenAppAlwaysAllow");
        AutomationProperties.SetAutomationId(allowOnce, "ScreenAppAllowOnce");
        AutomationProperties.SetName(dontAllow, ScreenAppPromptViewModel.DontAllowWords);
        AutomationProperties.SetName(allowOnce, ScreenAppPromptViewModel.AllowOnceWords);
        dontAllow.Click += (_, _) => model.Answer(ScreenAppChoice.DontAllow);
        alwaysAllow.Click += (_, _) => model.Answer(ScreenAppChoice.AlwaysAllow);
        allowOnce.Click += (_, _) => model.Answer(ScreenAppChoice.AllowOnce);
        dialog.Body = Styles.Text(ScreenAppPromptViewModel.ChoicesSentence, "DvTextParagraph");

        // One answer to a line at every width: an app's name can be as long as the dialog is wide.
        var answers = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        answers.Children.Add(dontAllow);
        answers.Children.Add(alwaysAllow);
        answers.Children.Add(allowOnce);
        dialog.Actions = answers;
        dialog.RegisterPropertyChangedCallback(Dialog.OpenProperty, (_, _) => Closed());
        model.PropertyChanged += (_, _) => Show();
        Children.Add(dialog);
        Show();
    }

    #endregion

    #region Private Methods

    private void Show()
    {
        if (model.Current is not { } request)
        {
            shown = null;
            dialog.Open = false;
            return;
        }

        if (shown != request.Id)
        {
            shown = request.Id;
            var question = model.Question!;
            var always = model.AlwaysAllowWords!;
            alwaysAllow.Content = new TextBlock { Text = always, TextWrapping = TextWrapping.Wrap, TextAlignment = TextAlignment.Center };
            AutomationProperties.SetName(alwaysAllow, always);

            // Each answer is described by what it answers, for a person who hears the button before the title.
            foreach (var answer in new[] { dontAllow, alwaysAllow, allowOnce })
            {
                AutomationProperties.SetFullDescription(answer, question);
            }

            dialog.Title = question;
        }

        dialog.Open = true;
    }

    // Escape, Back or the Close button: nothing is allowed, and the app asks again.
    private void Closed()
    {
        if (!dialog.Open && model.Current is { } request && request.Id == shown)
        {
            model.Close();
        }
    }

    #endregion
}
