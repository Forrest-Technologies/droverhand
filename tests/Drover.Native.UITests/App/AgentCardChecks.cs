namespace Drover.Native.Checks;

internal sealed partial class ScreenChecks
{
    #region Cards A Bot Shows

    // The figures of a board sit four to a row from this width, as the board draws them (agent-cards.md, 3.6).
    private const double BoardWide = 560;

    private const string BotName = "Check bot";

    private static readonly string[] focusable =
        ["CardTableSort0", "CardTableSort1", "CardTableSort2", "CardTableSort3", "CardBoardLink0", "CardTableRowsLater"];

    private static readonly string[] kinds = ["Checklist", "Table", "Board"];

    private static readonly string[] itemWords = ["To do", "Doing", "Done", "Failed"];

    // The checklist, table and board of the check bot's reply (AgentCardSamples), above the default card limits, shown
    // through the real tool. The unknown kind has no way through the tool, so its card is drawn the way the
    // conversation draws it and put in a popup.
    private async Task AgentCards()
    {
        await TheBotShowsItsCards();
        await A_board_reflows_its_figures_and_states();
        await A_board_row_link_shows_its_host_and_opens_outside_the_app();
        await A_card_table_sorts_by_keyboard();
        await A_long_table_is_drawn_through_the_list_window();
        await A_long_checklist_is_drawn_through_the_list_window();
        await Every_kind_fits_at_360_and_works_by_keyboard();
        await A_required_field_left_empty_says_it_is_needed_and_takes_the_focus();
        await A_card_of_an_unknown_kind_shows_its_fallback_and_no_buttons();
        await Step("shared conversation cards at 360 px", Approval_takeover_file_and_delegation_cards_share_one_frame_at_360);
        await Step("message actions inside bubbles", MessageActionsInsideBubbles);
        await Step("reply width follows the conversation pane", DocumentReplyFollowsPaneWidth);

        if (requiredWidths is not [0])
        {
            await AtWidth(PhoneWidth);
        }
    }

    private async Task BoardStatesKeepTheirRows()
    {
        var board = await Shown("CardBoard");
        var states = await Shown("CardBoardStates") as Panel
            ?? throw new CheckFailedException("the board state rows are missing");
        var rows = states.Children.OfType<FrameworkElement>().ToArray();
        Require(rows.Length == 3, $"the board shows {rows.Length} state rows");

        var bottom = DrawnBounds(states).Top;
        foreach (var row in rows)
        {
            var words = Descendants(row).OfType<TextBlock>().Select(DrawnBounds).ToArray();
            Require(words.Length == 2, "a board state needs its label and status");
            Require(Math.Abs(words[0].Top - words[1].Top) < 2, "the status needs to line up with its label");
            Require(words.All(word => word.Top >= bottom - 1), "a board state overlaps the previous row");
            bottom = words.Max(word => word.Bottom);
        }

        Require(bottom <= board.ActualHeight, "a board state extends below the board");

        Windows.Foundation.Rect DrawnBounds(FrameworkElement element) =>
            element.TransformToVisual(board).TransformBounds(new(0, 0, element.ActualWidth, element.ActualHeight));
    }

    private async Task TheBotShowsItsCards()
    {
        await Type("ComposerField", AgentCardSamples.Request);
        await Press("ComposerSend");
        try
        {
            await Shown("CardBoard");
            await Shown("CardTable");
            await Shown("CardChecklist");
        }
        catch (CheckFailedException failure)
        {
            // Only what is drawn: the list keeps collapsed parts, such as the failure line, whose words were never shown.
            var said = Find("MessageList") is { } list ? string.Join(" | ", DrawnWords(list).TakeLast(12)) : "no message list";
            throw new CheckFailedException($"{failure.Message}; the conversation ends: {said}", failure);
        }

        await Until("the reply's run to end", () => Find("ComposerStop") is null ? Find("ComposerSend") : null);
    }

    private async Task A_board_reflows_its_figures_and_states()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");

        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            var grid = await Shown("CardBoardFigures") as Grid ?? throw new CheckFailedException("the figures are not a grid");
            var columns = Width() >= BoardWide ? 4 : 2;
            await Until($"{columns} columns of figures", () => grid.ColumnDefinitions.Count == columns ? grid : null);
            await Until("the figures to be laid out", () => grid.Children.OfType<FrameworkElement>().All(figure => figure.ActualWidth > 0) ? grid : null);

            var places = grid.Children.OfType<FrameworkElement>()
                .Select(figure => figure.TransformToVisual(root).TransformPoint(new(0, 0))).ToArray();
            Require(places.Length == AgentCardSamples.BoardFigures, $"the board draws {places.Length} figures");
            Require(
                places.Take(columns).All(place => Math.Abs(place.Y - places[0].Y) <= 2),
                $"the first {columns} figures are not on one row at {Width():0} px");
            Require(places[columns].Y > places[0].Y + 1, $"the figure after the first {columns} does not start a new row");
            await BoardStatesKeepTheirRows();
        }

        var figure = figures().First();
        var value = Descendants(figure).OfType<TextBlock>().First(block => block.Text == "1,240");
        Require(
            value.Foreground is SolidColorBrush ink && ink.Color == Tokens.Color(figure, "DvText"),
            "a figure's value is not drawn in the text color");
        Require(
            AutomationProperties.GetName(figures().ElementAt(3)) == "Late parcels: 4, Needs attention",
            "a figure with a state does not say it in words");

        IEnumerable<FrameworkElement> figures() =>
            ((Grid)Find("CardBoardFigures")!).Children.OfType<FrameworkElement>();
    }

    private async Task A_board_row_link_shows_its_host_and_opens_outside_the_app()
    {
        var link = await Shown("CardBoardLink0") as Link ?? throw new CheckFailedException("the board row has no link");
        Require(link.Address == AgentCardSamples.BoardLinkAddress, $"the link goes to {link.Address}");
        Require(
            Words(Find("CardBoard")!).Contains($"({AgentCardSamples.BoardLinkHost})"),
            "the host is not shown beside the link before it is pressed");
        Require(
            AutomationProperties.GetName(link) == $"{AgentCardSamples.BoardLinkLabel}, {AgentCardSamples.BoardLinkHost}",
            "the link has the wrong accessible name");

        List<Uri> outside = [];
        List<string> inside = [];
        var opener = Link.Opener;
        Link.OpenedOutsideForCheck = outside.Add;
        Link.Opener = inside.Add;
        try
        {
            await Press("CardBoardLink0");
        }
        finally
        {
            Link.OpenedOutsideForCheck = null;
            Link.Opener = opener;
        }

        Require(outside.Count == 1 && outside[0].AbsoluteUri == AgentCardSamples.BoardLinkAddress, "the press did not open the address outside the app");
        Require(inside.Count == 0, "the press took the app to an address of its own");
    }

    private async Task A_card_table_sorts_by_keyboard()
    {
        await AtWidth(requiredWidths[0]);
        var original = await FirstColumn();
        Require(
            original.SequenceEqual(Enumerable.Range(1, original.Count).Select(AgentCardSamples.Orders)),
            "the table does not start in the bot's order");
        var headers = Enumerable.Range(0, 4).Select(index => Find($"CardTableSort{index}") as Pressable
            ?? throw new CheckFailedException($"column {index} has no sort header")).ToArray();
        Require(AutomationProperties.GetName(headers[0]) == "Sort by Orders", "the first header has the wrong accessible name");

        headers[0].Focus(FocusState.Keyboard);
        await Until("the first header to take focus", () => IsFocused(headers[0]) ? headers[0] : null);
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        FocusManager.TryMoveFocus(FocusNavigationDirection.Next, new FindNextElementOptions { SearchRoot = root });
        Require(IsFocused(headers[1]), "Tab from the first header does not land on the second");
        headers[0].Focus(FocusState.Keyboard);

        await Press("CardTableSort0");
        await Until("the table sorted up", () => Counts(FirstColumnNow(), 1, 1) ? headers[0] : null);
        Require(Said(headers[0], "Sorted up", IconName.ChevronUp), "the sorted column does not say Sorted up in words and a mark");
        Require(IsFocused(headers[0]), "the focus left the header that was pressed");

        await Press("CardTableSort0");
        await Until("the table sorted down", () => Counts(FirstColumnNow(), AgentCardSamples.TableRows, -1) ? headers[0] : null);
        Require(Said(headers[0], "Sorted down", IconName.ChevronDown), "the sorted column does not say Sorted down in words and a mark");

        await Press("CardTableSort0");
        await Until("the bot's order again", () => FirstColumnNow().SequenceEqual(original) ? headers[0] : null);
        Require(headers.All(header => AutomationProperties.GetItemStatus(header).Length == 0), "a header still says it is sorted");

        // Another column starts again at up, and takes the mark from the first.
        await Press("CardTableSort3");
        await Until("the table sorted by region", () => Said(headers[3], "Sorted up", IconName.ChevronUp) ? headers[3] : null);
        Require(AutomationProperties.GetItemStatus(headers[0]).Length == 0, "the first column still says it is sorted");
        await Press("CardTableSort3");
        await Press("CardTableSort3");
        await Until("the bot's order again", () => FirstColumnNow().SequenceEqual(original) ? headers[3] : null);

        // The rows drawn are the start of a page, so they are as many as the window holds, from this number onward.
        static bool Counts(List<string> drawn, int from, int step) =>
            drawn.Count > 0 && drawn.Select((value, index) => value == (from + index * step).ToString(CultureInfo.InvariantCulture)).All(same => same);
    }

    private async Task A_long_table_is_drawn_through_the_list_window()
    {
        var rows = await Shown("CardTableRows") as Panel ?? throw new CheckFailedException("the table rows are not a panel");
        var table = Find("CardTable")!;
        Require(rows.Children.Count is > 0 and <= 24, $"the table draws {rows.Children.Count} rows at once");
        Require(
            Descendants(table).OfType<TextBlock>().Count() < 400,
            $"the table holds {Descendants(table).OfType<TextBlock>().Count()} texts: one element for each of {AgentCardSamples.TableRows} rows");
        Require(Find("CardTableRowsEarlier") is null, "the first page offers earlier rows");

        var seen = new HashSet<string>(await FirstColumn());
        await PageToTheEnd("CardTableRowsLater", () => FirstColumnNow(), seen);
        Require(seen.Count == AgentCardSamples.TableRows, $"paging reached {seen.Count} of {AgentCardSamples.TableRows} rows");
        Require(rows.Children.Count <= 24, $"the last page draws {rows.Children.Count} rows");
        Require(
            FirstColumnNow().Last() == AgentCardSamples.Orders(AgentCardSamples.TableRows),
            "the last page does not end with the last row");

        // A sort from the end of the list lands on the start of the sorted list, with every row still in it.
        await Press("CardTableSort0");
        await Until("the sorted start of the table", () => FirstColumnNow().FirstOrDefault() == "1" ? rows : null);
        await PageToTheEnd("CardTableRowsLater", () => FirstColumnNow(), []);
        Require(FirstColumnNow().Last() == "1000", "the sorted table does not end with its largest row");
        await Press("CardTableSort0");
        await Press("CardTableSort0");
        await Until("the bot's order again", () => FirstColumnNow().FirstOrDefault() == AgentCardSamples.Orders(1) ? rows : null);
    }

    private async Task A_long_checklist_is_drawn_through_the_list_window()
    {
        var rows = await Shown("CardChecklistRows") as Panel ?? throw new CheckFailedException("the checklist rows are not a panel");
        Require(rows.Children.Count is > 0 and <= 24, $"the checklist draws {rows.Children.Count} rows at once");
        Require(
            Descendants(Find("CardChecklist")!).OfType<TextBlock>().Count() < 200,
            $"the checklist holds one element for each of {AgentCardSamples.ChecklistItems} items");

        var (_, word) = AgentCardSamples.ItemState(1);
        Require(Items().First() == $"{AgentCardSamples.ItemLabel(1)}, {word}", $"the first item says {Items().First()}");
        Require(
            Items().All(name => itemWords.Any(state => name.EndsWith($", {state}", StringComparison.Ordinal))),
            "an item does not say its state in words");

        var seen = new HashSet<string>(Items());
        await PageToTheEnd("CardChecklistRowsLater", Items, seen);
        Require(seen.Count == AgentCardSamples.ChecklistItems, $"paging reached {seen.Count} of {AgentCardSamples.ChecklistItems} items");
        var last = AgentCardSamples.ChecklistItems;
        Require(
            Items().Last() == $"{AgentCardSamples.ItemLabel(last)}, {AgentCardSamples.ItemState(last).Word}",
            "the last page does not end with the last item");

        IEnumerable<string> Items() => rows.Children.OfType<FrameworkElement>().Select(AutomationProperties.GetName);
    }

    private async Task Every_kind_fits_at_360_and_works_by_keyboard()
    {
        await Fits(360, "CardChecklist", "the checklist scrolls the conversation sideways");
        await Fits(360, "CardTable", "the table scrolls the conversation sideways");
        await Fits(360, "CardBoard", "the board scrolls the conversation sideways");
        await The_form_fits_at_360_with_double_text_size_and_sends_by_keyboard();

        await AtWidth(requiredWidths[0]);
        var scroller = await Shown("CardTableScroll") as ScrollViewer ?? throw new CheckFailedException("the table has no scroller");
        Require(scroller.ScrollableWidth > 1, "a table wider than the card does not scroll inside its frame");

        foreach (var name in kinds)
        {
            Require(Named($"{name} from {BotName}"), $"the {name.ToLowerInvariant()} card has no accessible name");
        }

        // Each control a card has takes the keyboard's focus, and Tab goes from one header to the next.
        foreach (var id in focusable)
        {
            var control = await Shown(id) as Control ?? throw new CheckFailedException($"{id} is not a control");
            control.Focus(FocusState.Keyboard);
            await Until($"{id} to take focus", () => IsFocused(control) ? control : null);
            Require(control.ActualHeight >= Targets.Minimum - 1, $"{id} is {control.ActualHeight:0} px tall");
        }
    }

    private async Task A_required_field_left_empty_says_it_is_needed_and_takes_the_focus()
    {
        var hosted = await HostCard(360, SampleForm());
        try
        {
            var first = Descendants(hosted.Card).OfType<Control>()
                .SingleOrDefault(control => AutomationProperties.GetName(control) == "Contact")
                ?? throw new CheckFailedException("the first form field is missing");
            var send = ByName(hosted.Card, SendAnswer)
                ?? throw new CheckFailedException("the form has no Send answer button");

            Activate(send);
            await Until("Contact to be marked as needed",
                () => ShownWords(hosted.Card).Contains("Contact is needed.") ? first : null);
            await Until("the first invalid field to take focus", () => IsFocused(first) ? first : null);
            Require(hosted.Sent.Count == 0, "the form sent with a required field empty");
        }
        finally
        {
            hosted.Close();
        }
    }

    private async Task The_form_fits_at_360_with_double_text_size_and_sends_by_keyboard()
    {
        var theme = ThemeTokens.Current;
        var black = ThemeTokens.Black;
        var baseSize = Tokens.Number("DvText13");
        var largerType = theme.Type with { Scale = [.. theme.Type.Scale.Select(size => size * 2)] };
        ThemeTokens.Apply(theme with { Type = largerType }, black);
        try
        {
            var hosted = await HostCard(360 - 32, SampleForm());
            try
            {
                var fields = Descendants(hosted.Card).OfType<Field>().Where(IsShown)
                    .OrderBy(field => field.TransformToVisual(hosted.Card).TransformPoint(new(0, 0)).Y).ToArray();
                Require(fields.Length == 3, "the form did not draw each text field");
                var label = Descendants(fields[0]).OfType<TextBlock>().First(block => block.Text == "Contact");
                Require(label.FontSize == 2 * baseSize, "the form label is not drawn at twice its normal size");
                var longLabel = Descendants(fields[1]).OfType<TextBlock>().First(block => block.Text == fields[1].Label);
                Require(longLabel.ActualHeight > longLabel.LineHeight, "the long number label did not wrap");
                Require(fields[1].Type == "number", "the number field does not request the number keyboard");
                Require(fields[2].Placeholder == "2026-12-31", "the date field does not show the date format");
                Require(!ScrollableSideways(hosted), "the form scrolls sideways with double text size at 360 px");
                Require(Descendants(hosted.Card).OfType<ComboBox>()
                    .Any(choice => AutomationProperties.GetName(choice) == "Room (optional)" && IsShown(choice)),
                    "the optional form choice is missing");
                Require(ByName(hosted.Card, YourAnswer) is null, "the alternative field is open before a choice");

                fields[0].Value = "Sam";
                fields[1].Value = "6";
                fields[2].Value = "2026-12-12";
                fields[2].TakeFocus();
                fields[2].SubmitFromKeyboard();
                await Until("the form answer to be posted", () => hosted.Sent.Count == 1 ? hosted.Card : null);
                Require(hosted.Sent.Single().Values is { Count: 3 } values && values["day"] == "2026-12-12",
                    "Enter in the last single-line field did not send the form values");
            }
            finally
            {
                hosted.Close();
            }
        }
        finally
        {
            ThemeTokens.Apply(theme, black);
        }
    }

    private static FormSpec SampleForm() => new(
        [
            new("contact", "Contact", "text", true, null, null, null),
            new("people", "People using the meeting room for the sample workshop", "number", true, 2, 8, null),
            new("day", "Day", "date", true, null, null, null),
            new("room", "Room", "choice", false, null, null, ["Small room", "Large room"]),
        ])
    {
        Title = "Book the sample meeting room",
        Fallback = "Contact, people, day and room",
    };

    // A kind from a newer version has no way through the tool, which refuses it, so its card is made as a
    // conversation makes one and shown in a popup the width of the window.
    private async Task A_card_of_an_unknown_kind_shows_its_fallback_and_no_buttons()
    {
        await AtWidth(requiredWidths[0]);
        const string Title = "A sample card from a newer version";
        const string Fallback = "Read this plain text fallback.";
        var spec = new CardSpec { Title = Title, Fallback = Fallback };
        var tool = new ToolCallView(Guid.NewGuid(), "conversation_show", "Show a card", "{}", "allow", "completed").ToCard() with
        {
            Card = spec,
            CardStatus = new(CardState.NotShown, CardStates.NotShown),
        };
        var card = new CardCall(tool);
        card.Show(tool, BotName);
        AutomationProperties.SetAutomationId(card, "CardUnknown");
        var content = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var popup = new Microsoft.UI.Xaml.Controls.Primitives.Popup
        {
            XamlRoot = content.XamlRoot,
            Child = new Border { Width = Width() - 32, Child = card },
            IsOpen = true,
        };

        try
        {
            await Shown("CardUnknown");
            var words = Words(card).ToList();
            Require(words.Contains(Title), "the unknown card does not show its title");
            Require(words.Contains(Fallback), "the unknown card does not show its fallback");
            Require(words.Contains(CardStates.NotShown), "the unknown card does not say this version cannot show it");
            Require(!Descendants(card).OfType<Microsoft.UI.Xaml.Controls.Button>().Any(button => IsShown(button)), "the unknown card has a button");
            Require(Descendants(card).Prepend(card).Any(element => AutomationProperties.GetName(element) == $"Card from {BotName}"), "the unknown card has the wrong accessible name");
            Require(!ScrollsSideways(card) && card.ActualWidth <= Width(), "the unknown card is wider than the window");
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private async Task Approval_takeover_file_and_delegation_cards_share_one_frame_at_360()
    {
        const int NarrowWidth = 360;
        await AtWidth(NarrowWidth);
        var callId = Guid.NewGuid();
        var tool = new ToolCallView(callId, "sandbox_run", "Run a command",
            """{"command":"sample check"}""", "ask", "awaiting_approval").ToCard();
        var approved = new TaskCompletionSource<bool>();
        var approval = new ToolCallCard
        {
            Card = tool,
            BotName = BotName,
            Decide = (id, decision) =>
            {
                approved.TrySetResult(id == callId && decision);
                return Task.FromResult<string?>(null);
            },
        };
        var takeover = new TakeoverCard { BotName = BotName, Reason = "Open the sample report and confirm its date." };
        var openedScreen = false;
        takeover.OpenScreen += (_, _) => openedScreen = true;

        var image = new FileCard
        {
            File = new SharedFile(Guid.NewGuid(), "sample-chart.png", "image/png", 80, "/sample-chart.png", true,
                DateTimeOffset.UnixEpoch, Caption: "Sample chart.", Width: 96, Height: 96),
        };
        var read = false;
        var text = new FileCard
        {
            File = new SharedFile(Guid.NewGuid(),
                "sample-quarterly-report-appendix-with-regional-totals-and-detailed-inventory-reconciliation-notes.txt",
                "text/plain", 128, "/sample-report.txt", true, DateTimeOffset.UnixEpoch,
                Caption: "Sample notes.", Preview: "Sample report preview."),
            ReadWhole = _ =>
            {
                read = true;
                return Task.FromResult(new FileText("The full sample report.", false));
            },
        };
        var audio = new FileCard
        {
            File = new SharedFile(Guid.NewGuid(), "sample-tone.mp3", "audio/mpeg", 432, "/sample-tone.mp3", true,
                DateTimeOffset.UnixEpoch),
        };
        var delegation = new DelegationCard
        {
            Item = new DelegationItem(callId, BotName, Guid.NewGuid(), "Check helper", "Find the sample report.",
                DelegationPhase.Done, "The report is ready.", DelegationRefusal.None, null, 0),
        };

        const string LongToolTitle = "List every open window on my phone right now";
        var firstTool = new ToolCallView(
            Guid.NewGuid(),
            "sample_windows",
            LongToolTitle,
            "{}",
            "write",
            "completed",
            DurationMs: 350).ToCard();
        var secondTool = new ToolCallView(
            Guid.NewGuid(),
            "sample_apps",
            "Read the active app window",
            "{}",
            "write",
            "completed",
            DurationMs: 350).ToCard();
        var singleStep = new WorkLedger();
        singleStep.Show([new([firstTool], null, false)]);
        var groupedSteps = new WorkLedger();
        groupedSteps.Show([new([firstTool], null, false), new([secondTool], null, false)]);

        FrameworkElement[] cards = [approval, takeover, image, text, audio, delegation];
        FrameworkElement[] examples = [.. cards, singleStep, groupedSteps];
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var room = Math.Min(NarrowWidth, Width()) - 32;
        var column = new StackPanel { Width = room };
        foreach (var card in examples)
        {
            column.Children.Add(card);
        }

        var popup = new Popup { XamlRoot = root.XamlRoot, Child = column, IsOpen = true };
        try
        {
            await Until("the card frames to be laid out", () => examples.All(card => IsShown(card)) ? column : null);

            var approve = CardAction(approval, "Approve");
            Require(approve.IsEnabled, "Approve should be enabled");
            Invoke(approve);
            await Until("the approval handler", () => approved.Task.IsCompletedSuccessfully ? approval : null);
            Require(await approved.Task, "Approve must send the answer for the waiting call");

            var open = CardAction(takeover, "Open the screen");
            Require(open.IsEnabled, "Open the screen should be enabled");
            Invoke(open);
            await Until("the takeover handler", () => openedScreen ? takeover : null);

            var expand = FileAction(text, "Show all");
            Require(expand.IsEnabled, "Show all should be enabled");
            Invoke(expand);
            await Until("the text file read handler", () => read ? text : null);
            var play = FileAction(audio, "Play");
            Require(play.IsEnabled, "Play should be enabled");
            Require(Words(image).Contains("Sample chart."), "the image card shows its caption");
            Require(Words(text).Contains("Sample notes."), "the text card shows its caption");
            const string LongFileName =
                "sample-quarterly-report-appendix-with-regional-totals-and-detailed-inventory-reconciliation-notes.txt";
            var longName = Descendants(text).OfType<TextBlock>().Single(block => block.Text == LongFileName);
            Require(longName.MaxLines == 1 && longName.TextWrapping == TextWrapping.NoWrap
                && longName.TextTrimming == TextTrimming.CharacterEllipsis,
                "a long file name stays on one trimmed line");
            Require(AutomationProperties.GetHeadingLevel(longName) == AutomationHeadingLevel.None,
                "the file name is not a heading");
            var imageName = Descendants(image).OfType<TextBlock>().Single(block => block.Text == "sample-chart.png");
            Require(imageName.MaxLines == 1 && imageName.TextWrapping == TextWrapping.NoWrap
                && imageName.TextTrimming == TextTrimming.CharacterEllipsis,
                "an image file name stays on one trimmed line");

            var singleTitle = Descendants(singleStep).OfType<TextBlock>()
                .Single(block => IsShown(block) && block.Text == LongToolTitle);
            Require(singleTitle.MaxLines == 2 && singleTitle.TextWrapping == TextWrapping.Wrap,
                "a long tool title gets two lines on a phone");
            var groupedTitle = Descendants(groupedSteps).OfType<TextBlock>()
                .Single(block => IsShown(block) && block.Text.StartsWith(LongToolTitle + ",", StringComparison.Ordinal));
            var groupedFacts = Descendants(groupedSteps).OfType<TextBlock>()
                .Single(block => block.Text == "2 steps · 0.7 s");
            var titleBounds = groupedTitle.TransformToVisual(groupedSteps)
                .TransformBounds(new(0, 0, groupedTitle.ActualWidth, groupedTitle.ActualHeight));
            var factsBounds = groupedFacts.TransformToVisual(groupedSteps)
                .TransformBounds(new(0, 0, groupedFacts.ActualWidth, groupedFacts.ActualHeight));
            Require(groupedTitle.MaxLines == 2 && groupedTitle.TextWrapping == TextWrapping.Wrap,
                "a grouped tool title gets two lines on a phone");
            Require(factsBounds.Top >= titleBounds.Bottom - 1,
                "grouped tool facts need their own line on a phone");
            var (portraitWidth, portraitHeight) = FileCard.PreviewSize(room, 918, 1984);
            Require(portraitWidth <= room && portraitHeight <= Tokens.Number("DvImageWidth")
                && Math.Abs(portraitWidth - portraitHeight * 918 / 1984) <= 1,
                "a phone screenshot keeps its aspect ratio inside the preview");
            Require(FileCard.PreviewSize(room, 96, 96) == (96, 96), "a small picture keeps its natural size");
            var imageFrame = Descendants(image).OfType<Facet>().Single();
            Require(Clear(imageFrame.Fill), "an image file has no filled frame");
            Require(Clear(imageFrame.Edge), "an image file has no frame edge");
            Require(!Clear(Surface(text).Fill), "a text file keeps the card surface");
            var reason = Descendants(takeover).OfType<TextBlock>()
                .Single(block => block.Text.StartsWith("Open the sample report", StringComparison.Ordinal));
            Require(reason.Style == (Style)Styles.Dictionary["DvTextBody"], "the takeover reason is primary body text");

            var disclosure = Descendants(delegation).OfType<Disclosure>().Single();
            var toggle = Descendants(disclosure).OfType<PlainButton>().Single(button =>
                Descendants(button).OfType<Icon>().Any(icon =>
                    icon.NameOfIcon is IconName.ChevronRight or IconName.ChevronDown));
            Require(AutomationProperties.GetName(toggle).StartsWith(BotName, StringComparison.Ordinal),
                "the delegation header names the bot");
            Require(toggle.IsEnabled, "The delegation header should be enabled");
            Invoke(toggle);
            await Until("the expanded delegation", () => disclosure.Open && Words(delegation).Contains("The report is ready.")
                ? delegation
                : null);
            var delegatedFrame = Descendants(delegation).OfType<CardFrame>().Single();
            Require(AutomationProperties.GetName(delegatedFrame) == disclosure.Title, "The delegation group needs its title");
            var delegatedTitle = Descendants(disclosure).OfType<TextBlock>()
                .Single(block => block.Text == disclosure.Title);
            var label = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
            Require(delegatedTitle.FontWeight.Weight == label.Weight, "the delegation title keeps the label weight");
            Require(delegatedTitle.Style == (Style)Styles.Dictionary["DvTextBody"],
                "the delegation title is primary text");
            var toggleBounds = toggle.TransformToVisual(delegatedFrame)
                .TransformBounds(new(0, 0, toggle.ActualWidth, toggle.ActualHeight));
            Require(toggleBounds.Left <= 1 && toggleBounds.Right >= delegatedFrame.ActualWidth - 1,
                "The whole delegation header must open the card");

            foreach (var card in cards)
            {
                var frames = Descendants(card).OfType<CardFrame>().Where(IsShown).ToArray();
                Require(frames.Length == 1, $"{card.GetType().Name} needs one visible card frame");
                var frame = frames[0];
                var bounds = frame.TransformToVisual(column).TransformBounds(new(0, 0, frame.ActualWidth, frame.ActualHeight));
                Require(bounds.Left >= -1 && bounds.Right <= room + 1 && !ScrollsSideways(frame),
                    $"{card.GetType().Name} extends past the conversation at {Width():0} px");
            }

            if (requiredWidths is not [0])
            {
                await AtWidth(requiredWidths[^1]);
                column.Width = Math.Min(Tokens.Number("DvMeasure"), Width() - 32);
                await Until("the work summaries to use the desktop line", () =>
                    singleTitle.TextWrapping == TextWrapping.NoWrap
                    && groupedTitle.TextWrapping == TextWrapping.NoWrap
                        ? groupedSteps
                        : null);
                titleBounds = groupedTitle.TransformToVisual(groupedSteps)
                    .TransformBounds(new(0, 0, groupedTitle.ActualWidth, groupedTitle.ActualHeight));
                factsBounds = groupedFacts.TransformToVisual(groupedSteps)
                    .TransformBounds(new(0, 0, groupedFacts.ActualWidth, groupedFacts.ActualHeight));
                Require(Math.Abs(titleBounds.Top - factsBounds.Top) <= 2,
                    "grouped tool facts should stay on the title line when the room is available");
            }
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private static Button CardAction(DependencyObject card, string label) =>
        Descendants(card).OfType<Button>().Single(button => IsShown(button) && button.Content as string == label);

    private static InlineAction FileAction(DependencyObject card, string label) =>
        Descendants(card).OfType<InlineAction>().Single(action => IsShown(action) && action.Label == label);

    private static bool Clear(Brush? brush) => brush is SolidColorBrush solid && solid.Color.A == 0;

    private static Facet Surface(DependencyObject card)
    {
        var frame = Descendants(card).OfType<CardFrame>().Single();
        for (var index = 0; index < VisualTreeHelper.GetChildrenCount(frame); index++)
        {
            if (VisualTreeHelper.GetChild(frame, index) is Facet facet)
            {
                return facet;
            }
        }

        throw new CheckFailedException("the card frame has no surface");
    }

    private async Task PageToTheEnd(string laterId, Func<IEnumerable<string>> shown, HashSet<string> seen)
    {
        var later = await Shown(laterId);
        var presses = 0;

        while (later.Visibility == Visibility.Visible && IsShown(later))
        {
            var before = shown().FirstOrDefault();
            Invoke(later);
            await Until("the next page", () => shown().FirstOrDefault() != before ? later : null);
            seen.UnionWith(shown());
            Require(++presses < 500, "paging never reached the end");
        }
    }

    private static void Invoke(FrameworkElement control)
    {
        if (FrameworkElementAutomationPeer.CreatePeerForElement(control)?.GetPattern(PatternInterface.Invoke)
            is not Microsoft.UI.Xaml.Automation.Provider.IInvokeProvider invoker)
        {
            throw new CheckFailedException("a control cannot be pressed through its automation peer");
        }

        invoker.Invoke();
    }

    private async Task<List<string>> FirstColumn()
    {
        await Shown("CardTableRows");
        return FirstColumnNow();
    }

    private List<string> FirstColumnNow() => Find("CardTableRows") is Panel rows
        ? [.. rows.Children.OfType<Border>().Select(row => ((Grid)row.Child).Children.OfType<TextBlock>()
            .First(text => Grid.GetColumn(text) == 0).Text)]
        : [];

    // A sort header says its order in words, in its status for assistive technology, and in the mark beside the words.
    private static bool Said(FrameworkElement header, string words, IconName mark) =>
        AutomationProperties.GetItemStatus(header) == words
        && Words(header).Contains(words)
        && Descendants(header).OfType<Icon>().Any(icon => icon.NameOfIcon == mark);

    #endregion
}
