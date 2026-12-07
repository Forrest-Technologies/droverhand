namespace Drover.Native.Pages;

/// <summary>What a person reads of a bot file before importing it: the bot's name, its model, and every character it will be told.</summary>
internal static class BotReview
{
    #region Public Methods

    public static IEnumerable<UIElement> Of(BotImportPreview bot)
    {
        var facts = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        facts.Children.Add(Parts.Fact("Adds the bot", Parts.Body(bot.Name)));

        if (!string.IsNullOrWhiteSpace(bot.Description))
        {
            facts.Children.Add(Parts.Fact("What it is for", Parts.Body(bot.Description)));
        }

        if (bot.Model is not null)
        {
            facts.Children.Add(Parts.Fact(
                "Model",
                Parts.Body($"{bot.Model} on {bot.ModelConnection}. You can change it later in the bot's settings.")));
        }

        facts.Children.Add(Parts.Fact(
            "Tools",
            Parts.Body("It starts with the standard tools for a new bot. The file cannot grant any others.")));
        facts.Children.Add(Parts.Fact(
            "Starts",
            Parts.Body("The bot starts paused and does nothing until you turn it on.")));
        yield return facts;
        yield return Instructions(bot);

        if (bot.Model is null)
        {
            var hint = new FlexPanel { Gap = 0 };
            hint.Children.Add(Parts.Small("No model is available for this bot yet."));
            hint.Children.Add(Links.Plain("Connect a model", Addresses.Models));
            hint.Children.Add(Parts.Small(", then import this."));
            yield return hint;
        }
    }

    #endregion

    #region Private Methods

    private static StackPanel Instructions(BotImportPreview bot)
    {
        var shown = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        const string Heading = "Instructions the bot will receive";
        shown.Children.Add(Parts.Title(Heading, AutomationHeadingLevel.Level3));

        if (bot.HiddenCharacters > 0)
        {
            shown.Children.Add(new StatusNote { Kind = NoteKind.Danger, Text = BotFileWords.Hidden(bot.HiddenCharacters) });
        }

        if (string.IsNullOrEmpty(bot.Instructions))
        {
            shown.Children.Add(Parts.Small("This bot file has no instructions."));
            return shown;
        }

        // The instructions are shown whole: the frame grows with them and long lines wrap, so nothing is off the screen.
        var text = Parts.Machine(bot.Instructions, "DvText13", "DvText");
        text.IsTextSelectionEnabled = true;
        AutomationProperties.SetName(text, Heading);
        var box = new Border { Child = text, Padding = new(Tokens.Number("DvSpace3")), BorderThickness = new(Tokens.Number("DvBorder")) };
        box.WhenShownOrRethemed(() => (box.Background, box.BorderBrush) = (Tokens.Brush(box, "DvBg0"), Tokens.Brush(box, "DvLine")));
        shown.Children.Add(box);
        return shown;
    }

    #endregion
}
