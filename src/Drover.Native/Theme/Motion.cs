namespace Drover.Native.Theme;

/// <summary>
/// The motion of the interface. Four things move, because four things are states worth seeing: a bot thinking, text
/// streaming, a tool running, work passing between bots. Each has a method here, and with reduced motion set each
/// leaves its element still in a static equivalent. The ticker of a working bot types its state out once when the
/// state changes. Only an explicitly chosen device background can also move at rest.
/// </summary>
public static class Motion
{
    #region Private Fields

    private const double Dim = 0.35;

    private static readonly Dictionary<UIElement, Storyboard> running = [];

    private static readonly Dictionary<TextBlock, Storyboard> typing = [];

    #endregion

    #region Properties

    /// <summary>True when the person asked the device for less motion. Set once by the platform at startup.</summary>
    public static bool IsReduced { get; set; }

    /// <summary>
    /// True when a live state loops for as long as it lasts: motion is wanted, and the theme loops its states.
    /// </summary>
    public static bool Loops => !IsReduced && ThemeTokens.Current.Motion.Live is LiveStyle.Loop;

    /// <summary>
    /// True when a live state shows as one fade to a still state, never a loop: motion is wanted, and the theme fades
    /// its states. The state is said in words either way, as every live state is.
    /// </summary>
    public static bool Fades => !IsReduced && ThemeTokens.Current.Motion.Live is LiveStyle.Fade;

    /// <summary>How long the one fade of a fading theme takes.</summary>
    public static TimeSpan FadeTime => TimeSpan.FromMilliseconds(Tokens.Number("DvDur3"));

    #endregion

    #region Public Methods

    /// <summary>A token duration as a time: zero when motion is reduced, as the web client's tokens are.</summary>
    public static TimeSpan Duration(string key) =>
        IsReduced ? TimeSpan.Zero : TimeSpan.FromMilliseconds(Tokens.Number(key));

    /// <summary>Vary only the opacity of the cached texture, never the content in front of it.</summary>
    internal static Action? AnimateBackground(WorkspaceBackground background, Action<byte> paint)
    {
        if (!background.Animates(IsReduced))
        {
            return null;
        }

        // A Skia canvas paints its own alpha. Only invalidate it when the next shade differs.
        var cycle = 10 * Tokens.Number("DvDurBreath");
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        var clock = new DispatcherTimer { Interval = Duration("DvDur2") };
        var last = byte.MaxValue;
        clock.Tick += (_, _) =>
        {
            var phase = elapsed.Elapsed.TotalMilliseconds % cycle / cycle;
            var alpha = (byte)Math.Round(byte.MaxValue * (0.725 + 0.275 * Math.Cos(phase * 2 * Math.PI)));
            if (alpha != last)
            {
                last = alpha;
                paint(alpha);
            }
        };
        clock.Start();
        return clock.Stop;
    }

    /// <summary>
    /// A bot is thinking: a slow breath of light, or in a theme that fades its states one fade up to fully lit.
    /// Still and fully lit with reduced motion.
    /// </summary>
    public static void Breathe(UIElement element)
    {
        if (IsReduced)
        {
            element.Opacity = 1;
            return;
        }

        if (Fades)
        {
            Start(element, new DoubleAnimation { From = Dim, To = 1, Duration = FadeTime });
            return;
        }

        var breath = new DoubleAnimationUsingKeyFrames
        {
            RepeatBehavior = RepeatBehavior.Forever,
            Duration = TimeSpan.FromMilliseconds(Tokens.Number("DvDurBreath")),
        };
        var half = TimeSpan.FromMilliseconds(Tokens.Number("DvDurBreath") / 2);
        breath.KeyFrames.Add(new DiscreteDoubleKeyFrame { KeyTime = TimeSpan.Zero, Value = Dim });
        breath.KeyFrames.Add(new EasingDoubleKeyFrame { KeyTime = half, Value = 1, EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut } });
        breath.KeyFrames.Add(new EasingDoubleKeyFrame { KeyTime = half + half, Value = Dim, EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut } });
        Start(element, breath);
    }

    /// <summary>Text is streaming: what just arrived fades in. It simply appears with reduced motion.</summary>
    public static void Arrive(UIElement element)
    {
        if (IsReduced)
        {
            element.Opacity = 1;
            return;
        }

        Start(element, new DoubleAnimation { From = 0, To = 1, Duration = Duration("DvDur1") });
    }

    /// <summary>Work passes between bots: one pulse, out and back. Still with reduced motion.</summary>
    public static void Pulse(UIElement element)
    {
        if (IsReduced)
        {
            element.Opacity = 1;
            return;
        }

        var pulse = new DoubleAnimationUsingKeyFrames();
        var beat = Duration("DvDur3");
        pulse.KeyFrames.Add(new DiscreteDoubleKeyFrame { KeyTime = TimeSpan.Zero, Value = Dim });
        pulse.KeyFrames.Add(new LinearDoubleKeyFrame { KeyTime = beat, Value = 1 });
        pulse.KeyFrames.Add(new LinearDoubleKeyFrame { KeyTime = beat + beat, Value = Dim });
        pulse.KeyFrames.Add(new DiscreteDoubleKeyFrame { KeyTime = beat + beat, Value = 1 });
        Start(element, pulse);
    }

    /// <summary>An element appears: it fades in over a token duration. This is a transition, not a state.</summary>
    public static void FadeIn(UIElement element, string durationKey = "DvDur2")
    {
        if (IsReduced)
        {
            element.Opacity = 1;
            return;
        }

        Start(element, new DoubleAnimation { From = 0, To = 1, Duration = Duration(durationKey) });
    }

    /// <summary>
    /// The state of a working bot changed: its ticker types the new words out once, a letter at a time over one beat,
    /// and holds them. They are simply there with reduced motion, and fade in once in a theme that fades its states.
    /// </summary>
    public static void Type(TextBlock block, string text)
    {
        StopTyping(block);
        block.Text = text;
        if (!Loops || text.Length is 0)
        {
            if (Fades)
            {
                FadeIn(block, "DvDur3");
            }

            return;
        }

        var letters = new ObjectAnimationUsingKeyFrames();
        var beat = Tokens.Number("DvDur3") / text.Length;
        for (var count = 1; count <= text.Length; count++)
        {
            letters.KeyFrames.Add(new DiscreteObjectKeyFrame
            {
                KeyTime = TimeSpan.FromMilliseconds(beat * (count - 1)),
                Value = text[..count],
            });
        }

        Storyboard.SetTarget(letters, block);
        Storyboard.SetTargetProperty(letters, nameof(TextBlock.Text));
        var storyboard = new Storyboard();
        storyboard.Children.Add(letters);
        storyboard.Completed += (_, _) => typing.Remove(block);
        typing[block] = storyboard;
        storyboard.Begin();
    }

    /// <summary>
    /// A tool succeeded as a person watched: the brush holds its color for half a breath, then eases back to the color
    /// at rest over the other half, once. It is at rest at once with reduced motion.
    /// </summary>
    public static void Settle(SolidColorBrush brush, Color rest)
    {
        if (IsReduced)
        {
            brush.Color = rest;
            return;
        }

        var half = TimeSpan.FromMilliseconds(Tokens.Number("DvDurBreath") / 2);
        var settle = new ColorAnimationUsingKeyFrames();
        settle.KeyFrames.Add(new DiscreteColorKeyFrame { KeyTime = half, Value = brush.Color });
        settle.KeyFrames.Add(new EasingColorKeyFrame
        {
            KeyTime = half + half,
            Value = rest,
            EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut },
        });
        Storyboard.SetTarget(settle, brush);
        Storyboard.SetTargetProperty(settle, nameof(SolidColorBrush.Color));
        var storyboard = new Storyboard();
        storyboard.Children.Add(settle);
        storyboard.Begin();
    }

    /// <summary>
    /// A transition: something opens or closes. <paramref name="at"/> is told how far along it is, from 0 to 1 on
    /// the ease-out the dialogs use, once for each frame the screen draws over the duration, then
    /// <paramref name="done"/> is called once. It runs once and stops; nothing repeats. With reduced motion
    /// <paramref name="done"/> is called at once. Calling what it returns stops it where it is, without calling
    /// <paramref name="done"/>.
    /// </summary>
    public static Action Ease(string durationKey, Action<double> at, Action done)
    {
        var whole = Duration(durationKey).TotalMilliseconds;
        if (whole <= 0)
        {
            done();
            return () => { };
        }

        var clock = System.Diagnostics.Stopwatch.StartNew();
        var stopped = false;

        void Stop()
        {
            if (!stopped)
            {
                stopped = true;
                CompositionTarget.Rendering -= Frame;
            }
        }

        void Frame(object? sender, object e)
        {
            var part = Math.Min(1, clock.Elapsed.TotalMilliseconds / whole);
            if (part >= 1)
            {
                Stop();
                done();
                return;
            }

            at(1 - Math.Pow(1 - part, 3));
        }

        CompositionTarget.Rendering += Frame;
        return Stop;
    }

    public static void StopTyping(TextBlock block)
    {
        if (typing.Remove(block, out var before))
        {
            before.Stop();
        }
    }

    /// <summary>The work ended, so the motion ends with it and the element is left as it is at rest.</summary>
    public static void Rest(UIElement element)
    {
        if (running.Remove(element, out var storyboard))
        {
            storyboard.Stop();
        }

        element.Opacity = 1;
    }

    #endregion

    #region Private Methods

    private static void Start(UIElement element, Microsoft.UI.Xaml.Media.Animation.Timeline animation)
    {
        Rest(element);
        Storyboard.SetTarget(animation, element);
        Storyboard.SetTargetProperty(animation, nameof(UIElement.Opacity));
        var storyboard = new Storyboard();
        storyboard.Children.Add(animation);
        storyboard.Completed += (_, _) => running.Remove(element);
        running[element] = storyboard;
        storyboard.Begin();
    }

    #endregion
}
