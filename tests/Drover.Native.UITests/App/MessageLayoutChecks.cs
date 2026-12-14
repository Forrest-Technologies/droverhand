namespace Drover.Native.Checks;

internal sealed partial class ScreenChecks
{
    #region Messages

    private async Task MessageActionsInsideBubbles()
    {
        var theme = ThemeTokens.Current;
        var black = ThemeTokens.Black;
        var background = ThemeTokens.Background;
        await CheckMessageBounds(328, singleRow: true);

        try
        {
            var larger = theme.Type with { Scale = [.. theme.Type.Scale.Select(size => size * 2)] };
            ThemeTokens.Apply(theme with { Type = larger }, black, background);
            await CheckMessageBounds(208, singleRow: false);
        }
        finally
        {
            ThemeTokens.Apply(theme, black, background);
        }
    }

    private async Task DocumentReplyFollowsPaneWidth()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var entry = new ChatEntry { Width = 328 };
        entry.Show(new(Guid.NewGuid().ToString(), false, "Sample reply in the document layout."),
            new(BotName, 0) { Style = ConversationStyle.Document });
        var popup = new Popup { XamlRoot = root.XamlRoot, Child = entry, IsOpen = true };
        try
        {
            await Until("the document reply", () => Descendants(entry).OfType<MarkdownView>().FirstOrDefault(IsShown));
            var head = Descendants(entry).OfType<Avatar>().Single(IsShown);
            var words = Descendants(entry).OfType<MarkdownView>().Single(IsShown);
            await Until("the words to clear the bot head in a narrow pane", () =>
                Bounds(words).Top >= Bounds(head).Bottom - 1 && Bounds(words).Left <= 1 ? words : null);

            var measure = Tokens.Number("DvMeasure");
            if (root.ActualWidth >= measure)
            {
                entry.Width = measure - (2 * Tokens.Number("DvSpace3"));
                await Until("the words to sit beside the bot head at reading width", () =>
                    Bounds(words).Left >= Bounds(head).Right ? words : null);
            }
        }
        finally
        {
            popup.IsOpen = false;
        }

        Windows.Foundation.Rect Bounds(FrameworkElement element) =>
            element.TransformToVisual(entry).TransformBounds(new(0, 0, element.ActualWidth, element.ActualHeight));
    }

    private async Task CheckMessageBounds(double width, bool singleRow)
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var column = new StackPanel { Width = width };
        var parameters = new ChatEntryParameters(BotName, 0)
        {
            Style = ConversationStyle.Bubbles,
            Reply = _ => { },
            Regenerate = _ => Task.CompletedTask,
        };
        bool[] senders = [true, false];
        foreach (var person in senders)
        {
            var entry = new ChatEntry();
            var words = person ? "Yes" : "Sample reply with a line that wraps before the message actions.";
            entry.Show(new(person ? "sample-message" : "sample-reply", person, words)
            {
                At = DateTimeOffset.UnixEpoch,
                MayReply = true,
                MayRegenerate = !person,
            }, parameters);
            column.Children.Add(entry);
        }

        var popup = new Popup { XamlRoot = root.XamlRoot, Child = column, IsOpen = true };
        try
        {
            await Until("both message timestamps", () => Descendants(column).OfType<PlainButton>()
                .Count(button => IsShown(button) && AutomationProperties.GetAutomationId(button) == "MessageTimestamp")
                == 2 ? column : null);
            foreach (var entry in column.Children.OfType<ChatEntry>())
            {
                var bubble = Descendants(entry).OfType<Facet>().Single(IsShown);
                var buttons = Descendants(bubble).OfType<PlainButton>().Where(IsShown).ToArray();
                var reply = Descendants(entry).OfType<MarkdownView>().Any(IsShown);
                Require(buttons.Length == (reply ? 4 : 3), "the message actions must share their bubble with the time");
                if (reply)
                {
                    Require(buttons.OfType<IconButton>().Any(button => button.Label == ChatRows.RegenerateLabel),
                        "the reply action is missing from the bubble");
                }

                var bounds = buttons.Select(button => button.TransformToVisual(bubble)
                    .TransformBounds(new(0, 0, button.ActualWidth, button.ActualHeight))).ToArray();
                if (singleRow)
                {
                    var middle = bounds[0].Top + (bounds[0].Height / 2);
                    Require(bounds.All(box => Math.Abs(box.Top + (box.Height / 2) - middle) <= 1),
                        "the timestamp does not line up with the copy and menu buttons");
                }

                for (var index = 0; index < buttons.Length; index++)
                {
                    var name = AutomationProperties.GetName(buttons[index]);
                    var box = bounds[index];
                    Require(!string.IsNullOrWhiteSpace(name), "a message action has no accessible name");
                    Require(box.Left >= -1 && box.Top >= -1 && box.Right <= bubble.ActualWidth + 1
                        && box.Bottom <= bubble.ActualHeight + 1, $"{name} extends outside its bubble at {width}px");
                    Require(box.Width >= Targets.Minimum - 1 && box.Height >= Targets.Minimum - 1,
                        $"{name} has a smaller hit target than the device requires");
                    Require(bounds.Take(index).All(other => other.Right <= box.Left + 1 || box.Right <= other.Left + 1
                        || other.Bottom <= box.Top + 1 || box.Bottom <= other.Top + 1),
                        $"{name} overlaps another message action");
                }
            }
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    #endregion
}
