namespace Drover.Native.Checks;

// The quick replies and the picker of agent-cards.md, 3.1 and 3.2, in the frame of section 2. They are drawn by the
// app's own CardCall, as the conversation draws them, in a popup of the window's width, with a send that records what
// the card posts. Every word and number here is a sample. A later issue's cards go in their own files.
internal sealed partial class ScreenChecks
{
    #region Picker And Quick Replies

    private const string PickerBot = "Check bot";

    private const string PickerTitle = "Which report should I start with?";

    private const string SomethingElse = "Something else";

    private const string YourAnswer = "Your answer";

    private const string SendAnswer = "Send answer";

    private static readonly string[] pickerChoices = ["Sales by region", "Returns", "Stock levels for every warehouse and every region of the sample shop, one by one"];

    // The widths the cards are drawn at. A card lays out by the width it is given, so each is hosted in a column of
    // that width and the window keeps the size the host system gave it.
    private static readonly int[] cardWidths = [360, 1280];

    private static readonly string[] replyLabels = ["The summary", "The full numbers", "Both"];

    private async Task PickerCards()
    {
        await Quick_replies_fit_at_360_and_work_by_keyboard();
        await The_picker_fits_at_360_and_works_by_keyboard();
        await Something_else_opens_a_field_only_when_chosen();
        await A_picker_of_100_choices_is_drawn_through_the_list_window();

    }

    private async Task Quick_replies_fit_at_360_and_work_by_keyboard()
    {
        foreach (var width in cardWidths)
        {
            var hosted = await HostCard(width, new RepliesSpec(replyLabels) { Title = "Next step", Fallback = "The summary, the full numbers or both." });
            var card = hosted.Card;
            try
            {
                Require(NameOf(card.Children[0]) == $"Quick replies from {PickerBot}", "the quick replies row has the wrong accessible name");
                Require(!ScrollableSideways(hosted), $"the quick replies scroll sideways at {width} px");
                Require(PrimaryButtons(card) == 0, "quick replies carry a primary button");
                Require(!ShownWords(card).Any(words => words == "Next step"), "quick replies draw a title");

                var buttons = replyLabels.Select(label => ByName(card, label) as Microsoft.UI.Xaml.Controls.Button
                    ?? throw new CheckFailedException($"{label} is not a button with that name")).ToList();
                foreach (var button in buttons)
                {
                    var label = (string)button.Content;
                    Require(AutomationProperties.GetFullDescription(button) == $"Sends \"{label}\" as your message.", $"{label} has the wrong description");
                    Require(button.ActualHeight >= Targets.Minimum - 1, $"{label} is {button.ActualHeight:0} px tall, under the target size");
                }

                buttons[0].Focus(FocusState.Keyboard);
                await Until("the first reply to take focus", () => IsFocused(buttons[0]) ? buttons[0] : null);
                FocusManager.TryMoveFocus(FocusNavigationDirection.Next, new FindNextElementOptions { SearchRoot = window.Content as FrameworkElement });
                Require(IsFocused(buttons[1]), "Tab from the first reply does not land on the second");

                Activate(buttons[1]);
                await Until("the press to be posted", () => hosted.Sent.Count > 0 ? card : null);
                Require(hosted.Sent is [{ Choices: [1] }], "a press does not send the index of the reply");
                await Until("the replies to be disabled", () => buttons.All(button => !button.IsEnabled) ? card : null);
            }
            finally
            {
                hosted.Close();
            }
        }
    }

    private async Task The_picker_fits_at_360_and_works_by_keyboard()
    {
        foreach (var width in cardWidths)
        {
            var hosted = await HostCard(width, new ChoicesSpec(pickerChoices, Multiple: false) { Title = PickerTitle, Fallback = "Choose a report." });
            var card = hosted.Card;
            try
            {
                Require(NameOf(card.Children[0]) == $"Question from {PickerBot}", "the picker has the wrong accessible name");
                Require(!ScrollableSideways(hosted), $"the picker scrolls sideways at {width} px");
                Require(ShownWords(card).Contains(PickerTitle), "the picker does not draw its title");
                Require(ShownWords(card).Contains("Waiting for you"), "the picker does not say it waits");
                Require(ByName(card, YourAnswer) is null, "Your answer is shown before Something else is chosen");

                var rows = Rows(card);
                Require(rows.Count == pickerChoices.Length + 1, $"the picker draws {rows.Count} rows for {pickerChoices.Length} choices and Something else");
                Require(NameOf(rows[^1]) == SomethingElse, "Something else is not the last row");
                foreach (var row in rows)
                {
                    var peer = FrameworkElementAutomationPeer.CreatePeerForElement(row) ?? throw new CheckFailedException("a row has no peer");
                    Require(peer.GetAutomationControlType() == AutomationControlType.RadioButton, $"{NameOf(row)} is not a radio button");
                    Require(row.ActualHeight >= Targets.Minimum - 1, $"{NameOf(row)} is {row.ActualHeight:0} px tall, under the target size");
                    Require(row.ActualWidth >= card.ActualWidth - Tokens.Number("DvSpace4") * 2 - 2, $"{NameOf(row)} is not the full width of the card");
                }

                Require(rows.Count(row => row.IsTabStop) == 1, "the list is not one tab stop");
                var send = ByName(card, SendAnswer) as Microsoft.UI.Xaml.Controls.Button ?? throw new CheckFailedException("Send answer is not a button with that name");
                Require(send is Button { Kind: ButtonKind.Primary }, "Send answer is not the primary button");
                Require(PrimaryButtons(card) == 1, $"the waiting picker has {PrimaryButtons(card)} primary buttons");
                Require(AutomationProperties.GetFullDescription(send) == PickerTitle, "Send answer is not described by the card's title");

                // Pressing with nothing chosen says so and sends nothing.
                Activate(send);
                await Until("the note for nothing chosen", () => ShownWords(card).Contains("Choose an answer first.") ? card : null);
                Require(hosted.Sent.Count == 0, "Send answer sent with nothing chosen");

                // Choosing a row never sends. Arrow keys move the focus and, for one to choose, the choice.
                rows[0].Focus(FocusState.Keyboard);
                await Until("the first row to take focus", () => IsFocused(rows[0]) ? rows[0] : null);
                Key(rows[0], VirtualKey.Down);
                await FocusedRow(card, 1);
                await Selected(card, 1);
                Require(hosted.Sent.Count == 0, "an arrow key sent the answer");
                Key(FocusedRow(card), VirtualKey.End);
                await FocusedRow(card, rows.Count - 1);
                Require(ByName(card, YourAnswer) is null, "End on the last row opened Your answer");
                Key(FocusedRow(card), VirtualKey.Home);
                await FocusedRow(card, 0);
                Key(FocusedRow(card), VirtualKey.Down);
                await FocusedRow(card, 1);
                await Selected(card, 1);

                Activate(send);
                await Until("the answer to be posted", () => hosted.Sent.Count > 0 ? card : null);
                Require(hosted.Sent is [{ Choices: [1] }], "Send answer does not send the chosen index");
                await Until("the answered state", () => ShownWords(card).Contains("You chose Returns.") ? card : null);
                Require(PrimaryButtons(card) == 0, "an answered picker still has a primary button");
                await Until("the focus to move to the answer line", () => FocusInside(card) ? card : null);
            }
            finally
            {
                hosted.Close();
            }
        }
    }

    private async Task Something_else_opens_a_field_only_when_chosen()
    {
        foreach (var width in cardWidths)
        {
            var hosted = await HostCard(width, new ChoicesSpec(pickerChoices, Multiple: false) { Title = PickerTitle, Fallback = "Choose a report." });
            var card = hosted.Card;
            try
            {
                var rows = Rows(card);
                var other = rows[^1];
                Require(ByName(card, YourAnswer) is null, "Your answer is shown at first");

                // Choosing another row does not open it.
                Activate(rows[0]);
                await Selected(card, 0);
                Require(ByName(card, YourAnswer) is null, "Your answer opened for a row that is not Something else");

                Activate(other);
                var field = await Until("Your answer", () => ByName(card, YourAnswer));
                var box = await Until("the text box of Your answer", () => Descendants(card).OfType<TextBox>().FirstOrDefault(IsShown));
                await Until("the focus to move into Your answer", () => IsFocused(box) ? box : null);
                Require(field.ActualWidth <= card.ActualWidth, "Your answer is wider than the card");
                Require(rows.All(row => !(row.Selected) || row == other), "a choice stays chosen beside Something else");

                // Send with nothing typed puts the problem on the field.
                var send = (Microsoft.UI.Xaml.Controls.Button)ByName(card, SendAnswer)!;
                Activate(send);
                await Until("the field's problem", () => ShownWords(card).Contains("Write your answer first.") ? card : null);
                Require(hosted.Sent.Count == 0, "Send answer sent an empty answer");

                await TypeInto(card, "Stock as well");

                // Escape hides the field, chooses nothing and puts the focus back on Something else.
                Key(box, VirtualKey.Escape);
                await Until("Your answer to hide", () => ByName(card, YourAnswer) is null ? card : null);
                await Until("the focus to return to Something else", () => IsFocused(other) ? other : null);
                Require(!other.Selected, "Something else stays chosen after Escape");
                Require(hosted.Sent.Count == 0, "Escape sent the answer");

                // Reopened, it holds what was typed, and Enter sends it.
                Activate(other);
                await Until("Your answer to open again", () => ByName(card, YourAnswer));
                var again = await Until("the text box of Your answer", () => Descendants(card).OfType<TextBox>().FirstOrDefault(IsShown));
                Require(again.Text == "Stock as well", "the typed text was lost when the field was hidden");
                var typed = await Until("the field of Your answer", () => Descendants(card).OfType<Field>().FirstOrDefault(IsShown));
                typed.SubmitFromKeyboard();
                await Until("the typed answer to be posted", () => hosted.Sent.Count > 0 ? card : null);
                Require(hosted.Sent is [{ Text: "Stock as well", Choices: [] or null }], "Enter did not send the typed text alone");
                await Until("the answered state", () => ShownWords(card).Contains("You answered: Stock as well") ? card : null);
            }
            finally
            {
                hosted.Close();
            }

            // With several to choose, Something else is ticked beside the others.
            var many = await HostCard(width, new ChoicesSpec(pickerChoices, Multiple: true) { Title = PickerTitle, Fallback = "Choose reports." });
            try
            {
                var rows = Rows(many.Card);
                foreach (var row in rows)
                {
                    var peer = FrameworkElementAutomationPeer.CreatePeerForElement(row) ?? throw new CheckFailedException("a row has no peer");
                    Require(peer.GetAutomationControlType() == AutomationControlType.CheckBox, $"{NameOf(row)} is not a check box");
                }

                Activate(rows[1]);
                Activate(rows[^1]);
                await Until("Your answer", () => ByName(many.Card, YourAnswer));
                Require(rows[1].Selected && rows[^1].Selected, "Something else replaced a ticked row");
                Activate(rows[^1]);
                await Until("Your answer to hide", () => ByName(many.Card, YourAnswer) is null ? many.Card : null);
                Require(rows[1].Selected, "unticking Something else unticked a row");
            }
            finally
            {
                many.Close();
            }
        }
    }

    private async Task A_picker_of_100_choices_is_drawn_through_the_list_window()
    {
        const int Count = 100;
        var options = Enumerable.Range(1, Count).Select(number => $"Option {number}").ToArray();

        var hosted = await HostCard(360, new ChoicesSpec(options, Multiple: false) { Title = "A sample picker of 100 choices", Fallback = "Choose one." });
        var card = hosted.Card;
        try
        {
            var first = Rows(card);
            Require(first.Count is > 0 and <= 30, $"a page of the picker holds {first.Count} rows, not at most 30");
            Require(ByName(card, "More choices") is not null, "a hundred choices show no way to more");
            Require(ByName(card, "Earlier choices") is null, "the first page offers earlier choices");

            // Down through the first page and past it: the rows made stay a page, and every choice is reached.
            first[0].Focus(FocusState.Keyboard);
            await Until("the first row to take focus", () => IsFocused(first[0]) ? first[0] : null);
            var most = first.Count;
            for (var step = 1; step <= 60; step++)
            {
                Key(FocusedRow(card), VirtualKey.Down);
                await FocusedRow(card, name: $"Option {step + 1}");
                most = Math.Max(most, Rows(card).Count);
            }

            Require(most <= 30, $"{most} row elements were made for the picker, more than a page");
            await Selected(card, name: "Option 61");

            // End lands on Something else, the last row of the whole list, and Home comes back to the first.
            Key(FocusedRow(card), VirtualKey.End);
            await FocusedRow(card, name: SomethingElse);
            Require(Rows(card).Count <= 30, "End made more than a page of rows");
            Key(FocusedRow(card), VirtualKey.Home);
            await FocusedRow(card, name: "Option 1");

            // The last choice is chosen and sent by its index, so nothing past the page was cut.
            Key(FocusedRow(card), VirtualKey.Up);
            Key(FocusedRow(card), VirtualKey.End);
            await FocusedRow(card, name: SomethingElse);
            Key(FocusedRow(card), VirtualKey.Up);
            await FocusedRow(card, name: "Option 100");
            await Selected(card, name: "Option 100");
            Activate((Microsoft.UI.Xaml.Controls.Button)ByName(card, SendAnswer)!);
            await Until("the answer to be posted", () => hosted.Sent.Count > 0 ? card : null);
            Require(hosted.Sent is [{ Choices: [99] }], "the hundredth choice was not sent by its index");
        }
        finally
        {
            hosted.Close();
        }

        // Quick replies take as many replies as the card has, through the same window.
        var labels = Enumerable.Range(1, Count).Select(number => $"Reply {number}").ToArray();
        var replies = await HostCard(360, new RepliesSpec(labels) { Title = "A sample row of 100 replies", Fallback = "Replies." });
        try
        {
            var shown = Descendants(replies.Card).OfType<Microsoft.UI.Xaml.Controls.Button>().Count(button => labels.Contains(NameOf(button)));
            Require(shown is > 0 and <= 30, $"a page of the quick replies holds {shown} buttons, not at most 30");
            Require(ByName(replies.Card, "More replies") is not null, "a hundred replies show no way to more");
        }
        finally
        {
            replies.Close();
        }
    }

    #endregion

    #region Card Hosting

    private async Task<HostedCard> HostCard(int width, CardSpec spec)
    {
        var tool = new ToolCallView(Guid.NewGuid(), "conversation_show", "Show a card", "{}", "allow", "completed").ToCard() with
        {
            Card = spec,
            CardStatus = new(CardState.Waiting, CardStates.Waiting),
        };
        var sent = new List<CardAnswer>();
        var card = new CardCall(tool)
        {
            Send = answer =>
            {
                sent.Add(answer);
                return Task.FromResult<string?>(null);
            },
        };
        card.Show(tool, PickerBot);
        var content = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var scroller = new ScrollViewer
        {
            HorizontalScrollMode = ScrollMode.Disabled,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            Height = 700,
            Content = card,
        };
        var popup = new Microsoft.UI.Xaml.Controls.Primitives.Popup
        {
            XamlRoot = content.XamlRoot,
            Child = new Border { Width = width, Child = scroller },
            IsOpen = true,
        };
        await Until("the card to be drawn", () => card.IsLoaded && card.ActualWidth > 0 ? card : null);
        await Task.Delay(300);
        return new HostedCard(card, sent, popup, scroller);
    }

    // The conversation's column is as wide as its window and does not scroll sideways, so a card that does not fit
    // would be cut off. Here the column is the scroller, and a card fits when nothing drawn in it passes its right edge.
    private static bool ScrollableSideways(HostedCard hosted) => Descendants(hosted.Card).OfType<FrameworkElement>()
        .Where(IsShown)
        .Any(element => element.TransformToVisual(hosted.Scroller).TransformBounds(new(0, 0, element.ActualWidth, element.ActualHeight)).Right
            > hosted.Scroller.ViewportWidth + 1);

    private static void Activate(FrameworkElement control)
    {
        if (FrameworkElementAutomationPeer.CreatePeerForElement(control)?.GetPattern(PatternInterface.Invoke) is not IInvokeProvider invoker)
        {
            throw new CheckFailedException($"{NameOf(control)} cannot be pressed through its automation peer");
        }

        invoker.Invoke();
    }

    /// <summary>
    /// Sends the key to the element as a key down, the path a pressed key takes to its handlers. The platform gives
    /// the app no public way to make a key event, so this builds one and raises it through the members the element
    /// itself raises its keys with. It exists only in the build made for the checks.
    /// </summary>
    private static void Key(FrameworkElement target, VirtualKey key)
    {
        const System.Reflection.BindingFlags Any = System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Static;
        var elementType = typeof(UIElement);
        var args = (KeyRoutedEventArgs)(typeof(KeyRoutedEventArgs)
            .GetConstructors(Any)
            .Single(constructor => constructor.GetParameters().Length == 5)
            .Invoke([target, key, VirtualKeyModifiers.None, null, null]));
        var routed = (RoutedEvent)elementType.GetProperty("KeyDownEvent", Any)!.GetValue(null)!;
        var context = elementType.GetNestedType("BubblingContext", Any)!;
        var bubble = context.GetField("Bubble", Any)!.GetValue(null);
        elementType.GetMethod("RaiseEvent", Any)!.Invoke(target, [routed, args, bubble]);
    }

    /// <summary>The name assistive technology reads: the one set on the control, else the one its peer gives.</summary>
    private static string NameOf(DependencyObject element) =>
        AutomationProperties.GetName(element) is { Length: > 0 } set
            ? set
            : element is FrameworkElement shown ? FrameworkElementAutomationPeer.CreatePeerForElement(shown)?.GetName() ?? string.Empty : string.Empty;

    private static FrameworkElement? ByName(DependencyObject root, string name) => Descendants(root)
        .OfType<FrameworkElement>()
        .FirstOrDefault(element => NameOf(element) == name && IsShown(element));

    /// <summary>The words drawn on screen inside the card: a part that is collapsed says nothing.</summary>
    private static List<string> ShownWords(DependencyObject card) =>
        [.. Descendants(card).OfType<TextBlock>().Where(IsShown).Select(block => block.Text)];

    // Descendants comes in no reading order, so the rows are put in the order they are drawn, top first.
    private static List<ChoiceRow> Rows(DependencyObject card) => [.. Descendants(card).OfType<ChoiceRow>().Where(IsShown)
        .OrderBy(row => row.TransformToVisual((UIElement)card).TransformPoint(new(0, 0)).Y)];

    private static int PrimaryButtons(DependencyObject card) =>
        Descendants(card).OfType<Button>().Count(button => button.Kind == ButtonKind.Primary && IsShown(button));

    private bool FocusInside(DependencyObject card) =>
        window.Content?.XamlRoot is { } root && FocusManager.GetFocusedElement(root) is DependencyObject focused
        && AncestorsOf(focused).Any(at => ReferenceEquals(at, card));

    private static IEnumerable<DependencyObject> AncestorsOf(DependencyObject element)
    {
        for (var at = element; at is not null; at = VisualTreeHelper.GetParent(at))
        {
            yield return at;
        }
    }

    private ChoiceRow FocusedRow(DependencyObject card) => Rows(card).FirstOrDefault(IsFocused)
        ?? throw new CheckFailedException("no row of the picker has the focus");

    private async Task FocusedRow(DependencyObject card, int index)
    {
        var rows = Rows(card);
        await Until($"row {index} to take focus", () => Rows(card).ElementAtOrDefault(index) is { } row && IsFocused(row) ? row : null);
        Require(rows.Count > index, "the row is gone");
    }

    private async Task FocusedRow(DependencyObject card, string name) =>
        await Until($"{name} to take focus", () => Rows(card).FirstOrDefault(row => NameOf(row) == name) is { } row && IsFocused(row) ? row : null);

    private async Task Selected(DependencyObject card, int index) =>
        await Until($"row {index} to be chosen", () => Rows(card).ElementAtOrDefault(index) is { Selected: true } row ? row : null);

    private async Task Selected(DependencyObject card, string name) =>
        await Until($"{name} to be chosen", () => Rows(card).FirstOrDefault(row => NameOf(row) == name) is { Selected: true } row ? row : null);

    private async Task TypeInto(DependencyObject card, string text)
    {
        var field = await Until("the field of Your answer", () => Descendants(card).OfType<Field>().FirstOrDefault(IsShown));
        var box = await Until("the text box of Your answer", () => Descendants(field).OfType<TextBox>().FirstOrDefault());
        box.Text = text;
        await Until("Your answer to hold what was typed", () => field.Value == text ? field : null);
    }

    private sealed record HostedCard(
        CardCall Card,
        List<CardAnswer> Sent,
        Microsoft.UI.Xaml.Controls.Primitives.Popup Popup,
        ScrollViewer Scroller)
    {
        public void Close() => Popup.IsOpen = false;
    }

    #endregion
}
