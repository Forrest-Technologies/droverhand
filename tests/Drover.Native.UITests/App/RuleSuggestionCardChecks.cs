namespace Drover.Native.Checks;

internal sealed partial class ScreenChecks
{
    #region Suggested Rule

    // The check model offers a rule only when the message contains this, period included.
    private const string SuggestedSentence = "Always ask me before sending an email.";

    private async Task SuggestedRuleCard()
    {
        await The_card_fits_at_360_and_works_by_keyboard();
        await A_press_keeps_the_scroll_position_and_moves_focus_to_the_line();

        if (requiredWidths is not [0])
        {
            await AtWidth(PhoneWidth);
        }
    }

    private async Task The_card_fits_at_360_and_works_by_keyboard()
    {
        await OfferSuggestion();
        await Fits(360, "RuleSuggestionCard", "the suggested rule card scrolls sideways");

        if (requiredWidths.Contains(360))
        {
            await AtWidth(360);
        }

        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var card = await Shown("RuleSuggestionCard");
        var yes = await Shown("RuleSuggestionYes");
        var no = await Shown("RuleSuggestionNo");
        var yesAt = yes.TransformToVisual(root).TransformPoint(new(0, 0));
        var noAt = no.TransformToVisual(root).TransformPoint(new(0, 0));
        var cardAt = card.TransformToVisual(root).TransformPoint(new(0, 0));
        Require(Math.Abs(yesAt.Y - noAt.Y) <= 2, "Yes and No are not on one row");
        Require(
            noAt.X >= cardAt.X - 1 && yesAt.X + yes.ActualWidth <= cardAt.X + card.ActualWidth + 1,
            "a button sits outside the card");
        Require(AutomationProperties.GetName(yes) == "Yes, add this rule", "Yes has the wrong accessible name");
        Require(AutomationProperties.GetName(no) == "No, do not add this rule", "No has the wrong accessible name");
        Require(
            await Shown("RuleSuggestionSentence") is TextBlock { TextWrapping: TextWrapping.Wrap },
            "the sentence is not plain wrapping text");

        no.Focus(FocusState.Keyboard);
        await Until("No to take focus", () => IsFocused(no) ? no : null);
        FocusManager.TryMoveFocus(FocusNavigationDirection.Next, new FindNextElementOptions { SearchRoot = root });
        Require(IsFocused(yes), "Tab from No does not land on Yes");
    }

    private async Task A_press_keeps_the_scroll_position_and_moves_focus_to_the_line()
    {
        var scroller = await Shown("MessageList") as ScrollViewer
            ?? throw new CheckFailedException("MessageList is not the message list");

        if (scroller.ScrollableHeight > 1)
        {
            scroller.ChangeView(null, 0, null, disableAnimation: true);
            await Until("the list at the top", () => scroller.VerticalOffset <= 1 ? scroller : null);
        }

        var before = scroller.VerticalOffset;
        var card = await Shown("RuleSuggestionCard");
        await Press("RuleSuggestionNo");
        Require(IsFocused(card), "focus left the card while its answer was sent");
        var line = await Shown("RuleSuggestionLine");
        try
        {
            await Until("focus on the collapsed line", () => IsFocused(line) ? line : null);
        }
        catch (CheckFailedException exception)
        {
            var focused = window.Content?.XamlRoot is { } root ? FocusManager.GetFocusedElement(root) : null;
            var controls = Descendants(line).OfType<Control>().Select(control =>
                $"{control.GetType().Name}: loaded={control.IsLoaded}, enabled={control.IsEnabled}, focus={control.FocusState}");
            logger.LogError(
                exception,
                "Suggested rule focus failed: focused={Focused}; loaded={Loaded}; size={Width}x{Height}; controls={Controls}",
                focused?.GetType().Name,
                line.IsLoaded,
                line.ActualWidth,
                line.ActualHeight,
                string.Join("; ", controls));
            throw;
        }
        var after = (Find("MessageList") as ScrollViewer)?.VerticalOffset ?? -1;
        Require(Math.Abs(after - before) <= 1, $"the list moved from {before:0.#} to {after:0.#}");
    }

    private async Task OfferSuggestion()
    {
        var replies = CountReplies();
        await Type("ComposerField", SuggestedSentence);
        await Press("ComposerSend");

        // The reply's text arrives before the run ends, so this wait cannot pass before that run has started.
        await Until("the suggestion's reply", () => CountReplies() > replies ? Find("MessageList") : null);
        await Until("the reply's run to end", () => Find("ComposerStop") is null ? Find("ComposerSend") : null);

        // Reopening must discard the old card's subscription before the new card answers the same suggestion.
        await Press("TalkBack");
        await Until("the crew without the conversation", () =>
            Find("CrewRow") is { } row && Find("ComposerField") is null ? row : null);
        await Press("CrewRow");
        await Until("ComposerField to be enabled", () =>
            Find("ComposerField") is TextBox { IsEnabled: true } field ? field : null);
        await Shown("RuleSuggestionYes");
    }

    private int CountReplies() =>
        Find("MessageList") is { } list
            ? Words(list).Count(words => words.Contains(settings.Reply, StringComparison.Ordinal))
            : 0;

    #endregion
}
