namespace Drover.Native.Chat;

/// <summary>
/// The live edge of a conversation while a bot works: the pieces of liveness the person chose, at the foot
/// of the conversation above the composer. The trail
/// lays a tick for each step of the run, the ticker types what the bot is doing once each time that changes, and the
/// live edge mark breathes while the bot thinks, names the tool while one runs, and stands lit while it writes. The
/// strip is one element to assistive technology, named with the state in words and the steps so far, whichever pieces
/// are drawn. A finished run shows its final elapsed time. The pieces read left to right as one line: the trail, the
/// words, the tool, the time. Words are in the interface face; only a tool's own name is machine text, and it stands
/// bare, without a frame, because it is a fact and not a button.
/// </summary>
public sealed class LiveStrip : Border
{
    #region Private Fields

    private readonly ThemeModel theme = ((App)Application.Current).Services.GetRequiredService<ThemeModel>();

    private readonly StackPanel statusLine = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly StackPanel trailLine = new()
    {
        Orientation = Orientation.Horizontal,
        Spacing = Tokens.Number("DvSpace2"),
    };

    private readonly LiveTrail trail = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly TextBlock earlier = Styles.Text(null, "DvTextCaption");

    private readonly TextBlock ticker = Styles.Text(null, "DvTextCaption");

    private readonly Grid edge = new() { VerticalAlignment = VerticalAlignment.Center };

    private readonly LiveLight light = new();

    private readonly TextBlock chipWords = Styles.Text(null, "DvTextMono");

    private readonly TextBlock elapsed = Styles.Text(null, "DvTextCaption");

    private bool ticking;

    private int clockVersion;

    private LiveWork work = LiveWork.Rest;

    private LiveEdge shownEdge = LiveEdge.None;

    private string? stateLabel;

    #endregion

    #region Constructors

    public LiveStrip()
    {
        Padding = new(Tokens.Number("DvSpace3"), 0, Tokens.Number("DvSpace3"), 0);
        Margin = new(0, 0, 0, Tokens.Number("DvSpace2"));
        CornerRadius = new(Tokens.Number("DvRadiusControl"));
        AutomationProperties.SetAutomationId(this, "LiveStrip");

        earlier.FontSize = ticker.FontSize = chipWords.FontSize = elapsed.FontSize = Tokens.Number("DvText12");
        earlier.VerticalAlignment = ticker.VerticalAlignment = elapsed.VerticalAlignment = VerticalAlignment.Center;
        chipWords.VerticalAlignment = VerticalAlignment.Center;
        ticker.FontWeight = (Windows.UI.Text.FontWeight)Tokens.Dictionary["DvWeightLabel"];
        foreach (var words in (TextBlock[])[earlier, ticker, chipWords, elapsed])
        {
            AutomationProperties.SetAccessibilityView(words, AccessibilityView.Raw);
        }

        light.Width = Tokens.Number("DvSpace2");
        light.Height = Tokens.Number("DvSpace4");
        edge.Children.Add(light);
        edge.Children.Add(chipWords);

        ticker.MaxWidth = chipWords.MaxWidth = Tokens.Number("DvTooltipWidth");
        ticker.TextTrimming = chipWords.TextTrimming = TextTrimming.CharacterEllipsis;
        statusLine.Children.Add(ticker);
        trailLine.Children.Add(earlier);
        trailLine.Children.Add(trail);
        var parts = new FlowPanel { Gap = Tokens.Number("DvSpace2") };
        parts.Children.Add(trailLine);
        parts.Children.Add(statusLine);
        parts.Children.Add(edge);
        parts.Children.Add(elapsed);
        Child = parts;

        Loaded += (_, _) => theme.PropertyChanged += ThemeChanged;
        Loaded += (_, _) => UpdateClock();
        Unloaded += (_, _) =>
        {
            theme.PropertyChanged -= ThemeChanged;
            StopClock();
        };
        ActualThemeChanged += (_, _) => Paint();
        Paint();
    }

    #endregion

    #region Properties

    /// <summary>The current or most recent finished run as the list knows it.</summary>
    public LiveWork Work
    {
        get => work;
        set
        {
            var stateChanged = value.State != work.State;
            var endChanged = value.EndedAt != work.EndedAt || value.BeganAt != work.BeganAt;
            work = value;
            Show(stateChanged);
            UpdateClock();
            if (endChanged)
            {
                WorkChanged?.Invoke();
            }
        }
    }

    internal string? StateLabel => stateLabel;

    internal event Action? StateLabelChanged;

    internal event Action? WorkChanged;

    #endregion

    #region Private Methods

    private void ThemeChanged(object? sender, System.ComponentModel.PropertyChangedEventArgs change)
    {
        if (change.PropertyName is nameof(ThemeModel.Choice))
        {
            Show(stateChanged: false);
        }
    }

    private void Show(bool stateChanged)
    {
        var style = theme.Liveness;
        var label = work.DisplayedState(style);
        if (stateLabel != label)
        {
            stateLabel = label;
            StateLabelChanged?.Invoke();
        }

        Visibility = work.Shown ? Visibility.Visible : Visibility.Collapsed;
        if (!work.Shown)
        {
            trail.Marks = [];
            shownEdge = LiveEdge.None;
            Motion.Rest(light);
            return;
        }

        trailLine.Visibility = Shown(style.Trail && work.Trail.Count > 0);
        trail.Visibility = Shown(work.Trail.Count > 0);
        trail.Marks = style.Trail ? work.Trail : [];
        earlier.Visibility = Shown(style.Trail && work.Earlier > 0);
        earlier.Text = $"+{work.Earlier}";

        ticker.Visibility = Shown(style.Ticker && work.EndedAt is null);
        if (work.EndedAt is not null)
        {
            Motion.StopTyping(ticker);
            Motion.Rest(ticker);
            ticker.Text = string.Empty;
        }
        else if (style.Ticker && (stateChanged || ticker.Text.Length is 0))
        {
            Motion.Type(ticker, work.State ?? string.Empty);
        }

        var marker = style.Edge && !(style.Ticker && work.Edge is LiveEdge.Waiting) ? work.Edge : LiveEdge.None;
        edge.Visibility = Shown(marker is not LiveEdge.None);
        ShowEdge(marker);
        if (stateChanged)
        {
            Paint();
        }
    }

    // The mark changes only when the state does, so a breath is not started again by every word that arrives.
    private void ShowEdge(LiveEdge wanted)
    {
        var tool = wanted is LiveEdge.Tool or LiveEdge.Waiting;
        chipWords.Text = wanted is LiveEdge.Waiting ? ConversationStatusViewModel.WaitingForYou : work.Tool ?? string.Empty;
        if (wanted == shownEdge)
        {
            return;
        }

        shownEdge = wanted;
        chipWords.Visibility = Shown(tool);
        light.Visibility = Shown(wanted is LiveEdge.Thinking or LiveEdge.Writing);
        light.State = wanted is LiveEdge.Writing ? LiveState.Writing : LiveState.Thinking;
        Paint();
    }

    // A running tool's name is in the theme's own color, as its tick is; a run that waits for a person is quiet.
    private void Paint()
    {
        var waiting = work.Edge is LiveEdge.Waiting;
        var key = waiting ? "DvText2" : "DvEmber";
        chipWords.Foreground = Tokens.Brush(this, key);
        ticker.Foreground = Tokens.Brush(this, work.Edge is LiveEdge.Tool ? "DvEmber" : waiting ? "DvText2" : "DvIon");
        earlier.Foreground = Tokens.Brush(this, "DvText3");
        elapsed.Foreground = Tokens.Brush(this, "DvText3");

        // It floats over the foot of the list, so it stands on the conversation's surface to stay readable over words.
        Background = Tokens.Brush(this, "DvBg0");
    }

    private void UpdateClock()
    {
        ShowElapsed();
        if (!IsLoaded || !work.Shown || work.BeganAt is null || work.EndedAt is not null)
        {
            StopClock();
            return;
        }

        if (!ticking)
        {
            ticking = true;
            _ = Tick(clockVersion);
        }
    }

    private async Task Tick(int version)
    {
        await Task.Delay(TimeSpan.FromSeconds(1));
        DispatcherQueue.TryEnqueue(() =>
        {
            if (version == clockVersion)
            {
                ShowElapsed();
                _ = Tick(version);
            }
        });
    }

    private void StopClock()
    {
        ticking = false;
        clockVersion++;
    }

    private void ShowElapsed()
    {
        var duration = work.Elapsed(DateTimeOffset.UtcNow);
        elapsed.Visibility = Shown(duration is not null);
        elapsed.Text = duration switch
        {
            { } time when work.EndedAt is null => Words.Clock(time),
            { } time => $"{work.State} · {Words.Clock(time)}",
            _ => string.Empty,
        };
        var name = duration is { } took
            ? $"{work.AccessibleName}, {(work.EndedAt is null ? "elapsed" : "took")} {Words.Duration(took)}"
            : work.AccessibleName;
        if (AutomationProperties.GetName(this) != name)
        {
            AutomationProperties.SetName(this, name);
        }
    }

    private static Visibility Shown(bool shown) => shown ? Visibility.Visible : Visibility.Collapsed;

    #endregion
}
