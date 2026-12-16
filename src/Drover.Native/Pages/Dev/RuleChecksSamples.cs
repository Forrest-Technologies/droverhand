namespace Drover.Native.Pages;

/// <summary>Sample server answers displayed through the same section that Models uses.</summary>
internal static class RuleChecksSamples
{
    #region Private Fields

    private static readonly string path = $"{SampleServer.Space}/decision-model";

    private static readonly DecisionModelKindResponse[] kinds =
    [
        new("sample_fixed", "Sample fixed provider", "required", "fixed", "sample-model"),
        new("sample_account", "Sample account provider", "required", "account", "sample-fast",
            ["sample-fast", "sample-precise"], KeyLabel: "API token"),
    ];

    private static readonly DecisionModelResponse pending =
        new("sample_fixed", "Sample fixed provider", null, null, "sample-model", false, "pending", null, null, null);

    private static readonly DecisionModelResponse ready = pending with
    {
        Status = "ready",
        HasKey = true,
        TestedAt = new(2026, 11, 28, 14, 5, 0, TimeSpan.Zero),
    };

    #endregion

    #region Public Methods

    public static IEnumerable<UIElement> Make()
    {
        const string Refused = "The sample provider refused the key. Check the key and try again.";
        var failed = ready with { Status = "failed", LastError = Refused };
        var failure = new DecisionModelTestResponse(false, "invalid_key", Refused, failed);
        return
        [
            Sample("Sample: connect or see a failed test", new SampleServer()
                .Answer("GET", path, new DecisionModelState(null, 0, kinds, true, FastComputerUseAllowed: true))
                .Answer("PUT", path, pending)
                .Answer("POST", $"{path}/test", failure)),
            Sample("Sample: tested connection", new SampleServer()
                .Answer("GET", path, new DecisionModelState(ready, 2, kinds, true, FastComputerUseAllowed: true))
                .Answer("POST", $"{path}/test", new DecisionModelTestResponse(true, null, "Connected. Answered in 32 ms.", ready))
                .Answer("PUT", $"{path}/key", pending)
                .Answer("DELETE", path, new { })),
            Sample("Sample: read-only", new SampleServer()
                .Answer("GET", path, new DecisionModelState(ready, 2, kinds, true, FastComputerUseAllowed: true)), "member"),
            Sample("Sample: turned off by policy", new SampleServer()
                .Answer("GET", path, new DecisionModelState(null, 0, [], false))),
            Sample("Sample: loading", new SampleServer().Hold("GET", path)),
        ];
    }

    #endregion

    #region Private Methods

    private static StackPanel Sample(string title, SampleServer server, string role = "owner")
    {
        var (api, session) = server.Connect(role);
        var section = new RuleChecksSection(new(api, session, Log.For<RuleChecksViewModel>()));
        section.Loaded += async (_, _) => await section.Load();
        var column = PageParts.Column(Styles.Text(title, "DvTextLabel"), section);
        FlowPanel.SetFullRow(column, true);
        return column;
    }

    #endregion
}
