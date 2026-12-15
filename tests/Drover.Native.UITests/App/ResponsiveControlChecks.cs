namespace Drover.Native.Checks;

internal sealed partial class ScreenChecks
{
    #region Shared Controls

    // The panel width can be much smaller than the window, especially in a side chat or a sheet.
    private async Task ResponsiveControls()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var column = new StackPanel { Width = 192 };
        var state = new Badge { Text = "Catalog available" };
        var menu = new Menu { Label = "Sample options", TriggerIcon = IconName.More, ShowTriggerLabel = false };
        var card = new ListCard
        {
            Title = "Sample connection",
            Facts = "Sample connection details",
            Status = state,
            Trailing = menu,
        };
        var choices = new SegmentedControl
        {
            Label = "Network",
            Options = [new("off", "No network"), new("named", "Approved hosts only"), new("all", "Unrestricted")],
            Value = "named",
        };
        var action = new Button { Content = "Use the settings of the sample workspace" };
        var mark = new Badge { Text = "Ready" };
        var more = new IconButton { Icon = IconName.More, Label = "More sample actions" };
        var line = new FlowPanel { Gap = Tokens.Number("DvSpace1"), Children = { mark, more } };
        column.Children.Add(card);
        column.Children.Add(choices);
        column.Children.Add(action);
        column.Children.Add(line);

        var popup = new Popup { XamlRoot = root.XamlRoot, Child = column, IsOpen = true };
        try
        {
            await Until("a narrow group of choices", () => IsShown(more) && IsShown(choices) ? column : null);
            var shown = Descendants(choices).OfType<PlainButton>().Where(IsShown).ToArray();
            Require(shown.Length == 3 && shown.Count(item => item.IsTabStop) == 1, "the choices lost a tab stop");
            // The visual tree enumerates siblings in reverse. Verify positions in the declared reading order.
            var radio = choices.Options.Select(option => shown.Single(button => AutomationProperties.GetName(button) == option.Label)).ToArray();
            Require(AutomationProperties.GetName(radio.Single(item => item.IsTabStop)) == "Approved hosts only",
                "the current network choice should have the tab stop");
            Require(radio.All(item => item.ActualHeight >= Targets.Minimum - 1), "a choice lost its tap target");
            Require(BoundsIn(radio[0], choices).Bottom <= BoundsIn(radio[1], choices).Top + 1
                && BoundsIn(radio[1], choices).Bottom <= BoundsIn(radio[2], choices).Top + 1,
                $"choices needing {choices.MinimumWidth} should stack in a {choices.ActualWidth} panel");
            var name = Descendants(card).OfType<TextBlock>().First(x => x.Text == card.Title);
            Require(BoundsIn(name, card).Bottom <= BoundsIn(state, card).Top + 1,
                "the status should move below the name in a narrow card");
            Require(BoundsIn(state, card).Right <= BoundsIn(menu, card).Left + 1, "the menu overlaps the state");
            Require(action.ActualHeight >= Targets.Minimum - 1, "a compact button lost its tap target");
            var words = Descendants(action).OfType<TextBlock>().FirstOrDefault(x => x.Text == action.Content as string);
            Require(words is not null && words.ActualHeight > action.FontSize * Tokens.Number("DvLeadingText"),
                "the full button label should wrap");
            var center = BoundsIn(mark, line);
            Require(Math.Abs(center.Top + center.Height / 2 - more.ActualHeight / 2) <= 1,
                "status and action are off center");

            column.Width = 360;
            await Until("the same choices side by side", () =>
                BoundsIn(radio[0], choices).Right <= BoundsIn(radio[1], choices).Left + 1
                && BoundsIn(radio[1], choices).Right <= BoundsIn(radio[2], choices).Left + 1 ? choices : null);
            Require(BoundsIn(name, card).Right <= BoundsIn(state, card).Left + 1,
                "the name and status should share a wide row");

            const string ProviderLabel = "Models for Sample connection";
            var catalog = new TextBlock { Text = "Sample model" };
            var activations = 0;
            void SetOpen(bool open)
            {
                activations++;
                card.SetDisclosure(ProviderLabel, open, true, SetOpen);
                card.Beneath = open ? catalog : null;
            }

            card.SetDisclosure(ProviderLabel, false, true, SetOpen);
            var toggle = await Until("the provider button", () => Descendants(card).OfType<PlainButton>()
                .FirstOrDefault(button => IsShown(button) && AutomationProperties.GetName(button) == ProviderLabel));
            Require(BoundsIn(toggle, card).Right <= BoundsIn(menu, card).Left + 1, "the provider button overlaps More");
            var peer = FrameworkElementAutomationPeer.CreatePeerForElement(toggle);
            if (peer?.GetPattern(PatternInterface.Invoke) is not IInvokeProvider press
                || peer.GetPattern(PatternInterface.ExpandCollapse) is not IExpandCollapseProvider disclosure)
            {
                throw new CheckFailedException("the provider must expose its action and expansion state");
            }

            press.Invoke();
            await Until("one press to show the models", () => IsShown(catalog) ? catalog : null);
            Require(activations == 1 && disclosure.ExpandCollapseState == ExpandCollapseState.Expanded,
                "the provider should expand once");
            press.Invoke();
            await Until("one press to hide the models", () => card.Beneath is null ? card : null);
            Require(activations == 2 && disclosure.ExpandCollapseState == ExpandCollapseState.Collapsed,
                "the provider should collapse once");
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private static Rect BoundsIn(FrameworkElement control, UIElement parent) =>
        control.TransformToVisual(parent).TransformBounds(new(0, 0, control.ActualWidth, control.ActualHeight));

    #endregion
}
