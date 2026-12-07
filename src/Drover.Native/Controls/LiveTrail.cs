namespace Drover.Native.Controls;

/// <summary>
/// The trail of a working run: one tick for each real step it took, oldest first. A bot's own step is drawn in the
/// cool accent while it is on it, a tool in the theme's own color while it runs and then green or red by how it ended,
/// and a step that is past in the quiet text color. The live tick carries the bloom. A new tick is laid once, growing
/// up over one short beat; nothing else moves. With reduced motion a new tick is simply there. The state is said in
/// words by what the trail stands in, so the trail itself is left out of what assistive technology reads.
/// </summary>
public sealed class LiveTrail : SKCanvasElement
{
    #region Private Fields

    private static readonly TimeSpan frame = TimeSpan.FromMilliseconds(33);

    private readonly DispatcherTimer clock = new() { Interval = frame };

    private readonly System.Diagnostics.Stopwatch laying = new();

    private IReadOnlyList<TrailMark> marks = [];

    #endregion

    #region Constructors

    public LiveTrail()
    {
        IsHitTestVisible = false;
        AutomationProperties.SetAccessibilityView(this, AccessibilityView.Raw);
        clock.Tick += (_, _) => Tick();
        Unloaded += (_, _) => clock.Stop();
        ActualThemeChanged += (_, _) => Invalidate();
    }

    #endregion

    #region Properties

    /// <summary>The ticks to draw, at most <see cref="LiveWork.MostMarks"/>. A tick added at the end is laid.</summary>
    public IReadOnlyList<TrailMark> Marks
    {
        get => marks;
        set
        {
            if (marks.SequenceEqual(value))
            {
                return;
            }

            var laid = value.Count > marks.Count;
            marks = value;
            Fit();
            if (laid && !Motion.IsReduced && IsLoaded)
            {
                laying.Restart();
                clock.Start();
            }

            Invalidate();
        }
    }

    // The room left around the ticks for their light: half the bloom, so the trail fits the foot of the list.
    private static double Bloom => Tokens.Number("DvBloomIon") / 2;

    private static double Weight => Tokens.Number("DvTravelLine");

    private static double Tall => Tokens.Number("DvSpace3");

    private static double Gap => Tokens.Number("DvSpace1");

    #endregion

    #region Private Methods

    protected override void RenderOverride(SKCanvas canvas, Size area)
    {
        var bloom = (float)Bloom;
        var grown = laying.IsRunning ? Math.Min(1, laying.Elapsed.TotalMilliseconds / Tokens.Number("DvDur2")) : 1;
        for (var index = 0; index < marks.Count; index++)
        {
            var mark = marks[index];
            var height = (float)(Tall * (index == marks.Count - 1 ? grown : 1));
            var left = bloom + (float)(index * (Weight + Gap));
            var top = bloom + (float)Tall - height;
            var color = Tokens.Color(this, ColorOf(mark)).ToSkia();
            var live = mark.Outcome is TrailOutcome.Live;
            using var paint = new SKPaint
            {
                Color = color,
                IsAntialias = true,
                ImageFilter = live ? SKImageFilter.CreateDropShadow(0, 0, bloom / 2, bloom / 2, color) : null,
            };
            var radius = (float)Weight / 2;
            canvas.DrawRoundRect(SKRect.Create(left, top, (float)Weight, height), radius, radius, paint);
        }
    }

    private static string ColorOf(TrailMark mark) => mark switch
    {
        { Outcome: TrailOutcome.Ok } => "DvOk",
        { Outcome: TrailOutcome.Failed } => "DvDanger",
        { Outcome: TrailOutcome.Live, Step: TrailStep.Tool } => "DvEmber",
        { Outcome: TrailOutcome.Live } => "DvIon",
        _ => "DvText3",
    };

    // The trail takes the room of its ticks and the light around them, and no more.
    private void Fit()
    {
        var bloom = Bloom;
        Width = marks.Count is 0 ? 0 : (marks.Count * (Weight + Gap)) - Gap + (2 * bloom);
        Height = Tall + (2 * bloom);
    }

    // The newest tick is laid over one beat, and the clock ends with it.
    private void Tick()
    {
        if (laying.Elapsed.TotalMilliseconds >= Tokens.Number("DvDur2"))
        {
            laying.Stop();
            clock.Stop();
        }

        Invalidate();
    }

    #endregion
}
