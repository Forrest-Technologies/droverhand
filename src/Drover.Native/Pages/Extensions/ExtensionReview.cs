namespace Drover.Native.Pages;

/// <summary>
/// What a person reads of an extension, before importing it and on its row afterwards: the tool server it names,
/// the settings it asks for, the themes it offers, and each rule in the words a bot's rule is read in.
/// </summary>
internal static class ExtensionReview
{
    #region Public Methods

    /// <summary>The second step of an import: everything the file holds, and what importing does and does not do.</summary>
    public static IEnumerable<UIElement> Of(ExtensionPreview preview)
    {
        if (!string.IsNullOrWhiteSpace(preview.Description))
        {
            yield return Parts.Small(preview.Description);
        }

        var id = new FlexPanel { Gap = Tokens.Number("DvSpace1") };
        id.Children.Add(Parts.Small("Extension id"));
        id.Children.Add(Parts.Machine(preview.PackageId, "DvText12", "DvText3"));
        yield return id;

        if (preview.AlreadyInstalled)
        {
            yield return new StatusNote
            {
                Kind = NoteKind.Info,
                Text = "This extension is already installed in this space.",
            };
            yield break;
        }

        yield return Parts.Small(
            "Importing does not give tools or rules to any bot or change anyone's appearance. You choose those separately afterward.");

        if (preview.Connection is { } connection)
        {
            yield return Ruled(Server(connection, preview.Parts.Settings));
        }

        foreach (var part in Offered(preview.Parts))
        {
            yield return Ruled(part);
        }
    }

    /// <summary>The themes and the rules an extension offers, each under its heading. Nothing when it offers neither.</summary>
    public static IEnumerable<StackPanel> Offered(ExtensionParts parts)
    {
        if (parts.Themes.Count > 0)
        {
            var themes = Block("Themes it offers");
            foreach (var theme in parts.Themes)
            {
                themes.Children.Add(Parts.Fact(theme.Name, Parts.Small(theme.Intent)));
            }

            themes.Children.Add(Parts.Small(
                "Each person chooses their own theme from Appearance in the account menu."));
            yield return themes;
        }

        if (parts.Rules.Count > 0)
        {
            var rules = Block("Rules it offers");
            foreach (var rule in parts.Rules)
            {
                rules.Children.Add(Parts.Fact(rule.Name ?? string.Empty, Parts.Small(RuleWords.Sentence(rule.Checkpoint ?? string.Empty, rule.Effect ?? string.Empty, rule.Conditions ?? []))));
            }

            rules.Children.Add(Parts.Small(
                "Importing makes a rule available under Rules in the bot settings. It does not apply until you add it to a bot."));
            yield return rules;
        }
    }

    /// <summary>A part of the review under a line, so each reads as its own block.</summary>
    public static Border Ruled(UIElement part)
    {
        var rule = new Border { Child = part, Padding = new(0, Tokens.Number("DvSpace3"), 0, 0), BorderThickness = new(0, Tokens.Number("DvBorder"), 0, 0) };
        rule.WhenShownOrRethemed(() => rule.BorderBrush = Tokens.Brush(rule, "DvLine"));
        return rule;
    }

    #endregion

    #region Private Methods

    private static StackPanel Block(string heading)
    {
        var block = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        block.Children.Add(Parts.Title(heading, AutomationHeadingLevel.Level3));
        return block;
    }

    private static StackPanel Server(ExtensionConnectionPreview connection, IReadOnlyList<ExtensionSetting> settings)
    {
        var server = Block("Tool server");
        server.Children.Add(Parts.Machine(connection.Host, "DvText20", "DvText"));

        var facts = new StackPanel { Spacing = Tokens.Number("DvSpace3") };
        facts.Children.Add(Parts.Fact("Called", Parts.Body(connection.Name)));
        facts.Children.Add(Parts.Fact("Full address", Parts.Machine(connection.Url, "DvText12", "DvText3")));
        facts.Children.Add(Parts.Fact(
            "Sign-in method",
            Parts.Body(ExtensionWords.Auth(connection.Auth, connection.HeaderName, connection.AsksForHeader))));

        if (settings.Count > 0)
        {
            facts.Children.Add(Parts.Fact(
                "Settings to fill in when you connect",
                Lines(settings.Select(setting => (setting.Label, setting.Help)))));
        }

        if (connection.SuggestedTools.Count > 0)
        {
            facts.Children.Add(Parts.Fact(
                "Suggested tools for a bot",
                Lines(connection.SuggestedTools.Select(tool => (tool.Name, tool.Why)), machine: true)));
        }

        server.Children.Add(facts);

        if (!connection.Available)
        {
            server.Children.Add(new StatusNote
            {
                Kind = NoteKind.Info,
                Text = "Tool connections are turned off on this server. The tool server will remain disconnected, but the rest of the file will be imported.",
            });
            return server;
        }

        server.Children.Add(Parts.Small(
            "The import does not contact this tool server. Connect it afterward, then grant its tools from the bot settings."));

        if (connection.DependsOnSettings)
        {
            server.Children.Add(new StatusNote
            {
                Kind = NoteKind.Info,
                Text = "One of its settings controls where calls go. You will see the full address and confirm any local address when you connect.",
            });
        }
        else if (connection.IsLocal)
        {
            server.Children.Add(new StatusNote
            {
                Kind = NoteKind.Info,
                Text = "This address is local to the server or does not use HTTPS. You must confirm it before connecting.",
            });
        }

        return server;
    }

    /// <summary>A name and what is said of it, one pair a line.</summary>
    public static StackPanel Lines(IEnumerable<(string Name, string About)> pairs, bool machine = false)
    {
        var lines = new StackPanel { Spacing = Tokens.Number("DvSpace1") };
        foreach (var (name, about) in pairs)
        {
            var line = new Grid();
            line.ColumnDefinitions.Add(new() { Width = GridLength.Auto });
            line.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            var said = Parts.Body(string.IsNullOrWhiteSpace(about) ? null : $": {about}");
            Grid.SetColumn(said, 1);
            line.Children.Add(machine ? Parts.Machine(name, "DvText12", "DvText3") : Parts.Body(name));
            line.Children.Add(said);
            lines.Children.Add(line);
        }

        return lines;
    }

    #endregion
}
