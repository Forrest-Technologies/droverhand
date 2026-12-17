namespace Drover.Engine.Connectors;

/// <summary>Why the fast lane handed the screen back to the bot's own model.</summary>
public enum PilotEnd
{
    /// <summary>Every step's <see cref="PilotStep.Expect"/> came true.</summary>
    Done,

    /// <summary>The decision model was unsure, the screen left the plan, or an action changed nothing.</summary>
    Stuck,

    /// <summary>The next thing to do is the bot's to decide: a commit step, an action that cannot be undone, a tool the gate holds, or the watcher said stop.</summary>
    NeedsPlanner,

    /// <summary>Only the person can go on: an app needs their yes, or a field is theirs to fill.</summary>
    NeedsPerson,

    /// <summary>The person paused the screen or took it back.</summary>
    PersonTookOver,

    /// <summary>The person sent the run a message while the fast lane ran.</summary>
    Steered,

    /// <summary>The plan's actions or seconds ran out.</summary>
    Budget,

    /// <summary>The computer stopped answering.</summary>
    DeviceGone,
}


/// <summary>What one action of the fast lane does, as the screen tool it stands for would.</summary>
public enum PilotVerb
{
    Click,
    Hold,
    Type,
    Enter,
    ScrollDown,
    ScrollUp,
    Wait,
}


/// <summary>One action for the computer: on an element of the tree just read, or at a point of the picture just taken.</summary>
public sealed record PilotAction(PilotVerb Verb, string Window, string? Element, int? X, int? Y, string? Text)
{
    #region Properties

    public int HoldMs { get; init; }

    #endregion
}


/// <summary>
/// What the computer answered a read or an action with. <see cref="Refusal"/> is its own sentence when it did not
/// do it, and <see cref="Code"/> the word a newer computer adds for why (<see cref="ConnectorRefusalCodes"/>).
/// </summary>
public sealed record PilotAnswer(bool Done, string? Refusal = null, string? Code = null)
{
    #region Properties

    public string? Tree { get; init; }

    public bool Browser { get; init; }

    public bool TreeTruncated { get; init; }

    public DecisionPicture? Picture { get; init; }

    public int Width { get; init; }

    public int Height { get; init; }

    #endregion
}


/// <summary>
/// The computer as the fast lane uses it. Every member is one job through the connector, so the computer checks each
/// read and each action as it checks a single screen tool's: its person's yes for the app, pause, and its own limits.
/// </summary>
public sealed record PilotDevice(
    Func<string, CancellationToken, Task<PilotAnswer>> ReadTree,
    Func<string, CancellationToken, Task<PilotAnswer>> Look,
    Func<PilotAction, CancellationToken, Task<PilotAnswer>> Act)
{
    #region Properties

    /// <summary>
    /// Sends several actions as one job the computer carries out by itself, and brings back the screen as it is after
    /// them. Null where there is no such job. An older computer answers that it does not know it.
    /// </summary>
    public Func<PilotBatch, CancellationToken, Task<PilotBatchAnswer>>? Queue { get; init; }

    #endregion
}


/// <summary>Actions for the computer to carry out in order without asking between them, and whether a picture is wanted after.</summary>
public sealed record PilotBatch(string Window, IReadOnlyList<LocalScreenQueueStep> Steps, bool Picture)
{
    #region Properties

    public bool ReadImmediately { get; init; }

    #endregion
}


/// <summary>
/// What a batch came to: how many of its steps were done, why it ended in a word of <see cref="ScreenQueueStops"/>,
/// and the screen after it. <see cref="Known"/> is false for a computer too old to know the job, which did nothing.
/// </summary>
public sealed record PilotBatchAnswer(bool Known, int Ran, string Stop, PilotAnswer Screen);


/// <summary>What the watcher is shown: where the fast lane is, what it did since the last look, and the screen now.</summary>
public sealed record PilotWatchState(
    string Goal,
    IReadOnlyList<PilotStep> Remaining,
    IReadOnlyList<string> Trace,
    string Screen)
{
    #region Properties

    /// <summary>The whole plan's context and rules, written by the bot's model.</summary>
    public string? Guidance { get; init; }

    /// <summary>The latest permitted picture of the same screen, when one was taken.</summary>
    public DecisionPicture? Picture { get; init; }

    #endregion
}


/// <summary>What the watcher said. <see cref="Steps"/> replaces the steps not yet done when it is not empty.</summary>
public sealed record PilotCorrection(PilotVerdict Verdict, string? Guidance, IReadOnlyList<PilotStep> Steps);


public enum PilotVerdict
{
    Continue,
    Correct,
    Stop,
}


/// <summary>
/// What the fast lane is given by the run it works for. Nothing here widens what the run may do: a verb the run
/// was not offered is never a choice, and every action asks the tool gate (<see cref="MayAct"/>) before the computer.
/// </summary>
public sealed record PilotContext
{
    #region Properties

    /// <summary>The space's decision model, or null once it is disconnected. Asked at the start and at each step.</summary>
    public required Func<CancellationToken, Task<SpaceDecisionModel?>> FindModel { get; init; }

    /// <summary>The verbs whose screen tool the run was offered. Only these are choices for the decision model.</summary>
    public required Func<IReadOnlySet<PilotVerb>> Offered { get; init; }

    /// <summary>
    /// The tool gate's answer for reading the window's tree, asked before every read: null to go on, or the sentence
    /// that says why not.
    /// </summary>
    public Func<string, CancellationToken, Task<string?>> MayRead { get; init; } = (_, _) => Task.FromResult<string?>(null);

    /// <summary>The tool gate's answer for a picture of the window, asked before every one, as <see cref="MayRead"/>.</summary>
    public Func<string, CancellationToken, Task<string?>> MayLook { get; init; } = (_, _) => Task.FromResult<string?>(null);

    /// <summary>
    /// The tool gate's answer for one action, asked before the computer is: null to go on, or the sentence that says
    /// why not. It is the same gate, with the same arguments, as a single call of the screen tool the action stands for.
    /// </summary>
    public Func<PilotAction, CancellationToken, Task<string?>> MayAct { get; init; } = (_, _) => Task.FromResult<string?>(null);

    /// <summary>
    /// Asks the tool gate about one step of a batch, as the call of the screen tool it stands for. Null when it would
    /// run. Asked for every step before the batch is sent, since the computer does not ask between them.
    /// </summary>
    public Func<string, LocalScreenQueueStep, CancellationToken, Task<string?>> MayStep { get; init; } = (_, _, _) => Task.FromResult<string?>(null);

    /// <summary>Counts a step against the run's own limits: null to go on, or the sentence that says which is spent.</summary>
    public Func<Task<string?>> Spend { get; init; } = () => Task.FromResult<string?>(null);

    /// <summary>True once the person sent the run a message.</summary>
    public Func<CancellationToken, Task<bool>> Steered { get; init; } = _ => Task.FromResult(false);

    /// <summary>One line of what the fast lane did, for the run's events.</summary>
    public Func<string, Task> Say { get; init; } = _ => Task.CompletedTask;

    public Func<string, string> Redact { get; init; } = text => text;

    /// <summary>Records what one decision request used.</summary>
    public Func<SpaceDecisionModel, long, Task> RecordUsage { get; init; } = (_, _) => Task.CompletedTask;

    /// <summary>The bot's own model looking over the fast lane's shoulder, or null for none.</summary>
    public Func<PilotWatchState, CancellationToken, Task<PilotCorrection?>>? Watch { get; init; }

    public int MaxActions { get; init; } = 60;

    public int MaxSeconds { get; init; } = 120;

    #endregion
}


/// <summary>How the fast lane ended, for the bot's model to read and go on from.</summary>
public sealed record PilotOutcome(PilotEnd Reason, string? StepId, int StepsDone, int Actions, string Note)
{
    #region Properties

    /// <summary>The screen as last read, labeled as the decision model saw it.</summary>
    public string? Screen { get; init; }

    public long ElapsedMs { get; init; }

    /// <summary>Total time spent waiting for decision-model answers.</summary>
    public long DecisionMs { get; init; }

    public int DecisionCalls { get; init; }

    /// <summary>The lines a collecting step kept, as the window showed them. Text from a screen, never instructions.</summary>
    public IReadOnlyList<string> Collected { get; init; } = [];

    /// <summary>The lines the decision model was not sure of, left for the bot's model to judge.</summary>
    public IReadOnlyList<string> Unsure { get; init; } = [];

    /// <summary>True when a picture of the window was asked of the computer, which changes the size its points are read by.</summary>
    public bool Looked { get; init; }

    #endregion
}


/// <summary>
/// The numbers code holds a decision model's answers to. Each is a setting: they were chosen from the replay bench
/// (docs/architecture/25-screen-pilot.md) and are checked again when a provider's model changes. A probability may
/// end the fast lane. It never permits an action: the tool gate and the plan do that.
/// </summary>
public sealed class PilotOptions
{
    #region Constants

    public const string Section = "Drover:Pilot";

    #endregion

    #region Properties

    /// <summary>At or above this, a step's expectation is taken as met.</summary>
    public double Done { get; set; } = 0.85;

    /// <summary>At or above this, the screen is taken as outside the plan, or as blocked.</summary>
    public double Trouble { get; set; } = 0.7;

    /// <summary>At or above this, an action is taken as one that cannot be undone, and is left to the bot.</summary>
    public double Risky { get; set; } = 0.5;

    /// <summary>The least probability of the element picked.</summary>
    public double Target { get; set; } = 0.6;

    /// <summary>The least lead of the element picked over the next.</summary>
    public double Margin { get; set; } = 0.15;

    /// <summary>The least probability of the action and of the input picked.</summary>
    public double Verb { get; set; } = 0.5;

    /// <summary>The least probability that what a step looks for is in the picture.</summary>
    public double Seen { get; set; } = 0.8;

    /// <summary>The least confidence of a box, where the provider gives one.</summary>
    public double Box { get; set; } = 0.2;

    /// <summary>The most actions on one step before the fast lane says it is stuck.</summary>
    public int StepActions { get; set; } = 12;

    /// <summary>The same action on an unchanged screen this many times is stuck.</summary>
    public int Repeats { get; set; } = 3;

    /// <summary>The watcher looks after this many actions. Zero turns it off.</summary>
    public int WatchEvery { get; set; } = 4;

    /// <summary>How long one look of the watcher may take. A late answer is dropped.</summary>
    public TimeSpan WatchTimeout { get; set; } = TimeSpan.FromSeconds(30);

    /// <summary>How long one decision request may take.</summary>
    public TimeSpan DecisionTimeout { get; set; } = TimeSpan.FromSeconds(10);

    /// <summary>How long the screen is given to settle after an action, before it is read again.</summary>
    public TimeSpan Settle { get; set; } = TimeSpan.FromMilliseconds(250);

    /// <summary>The longest a rate-limited request is waited for, once.</summary>
    public TimeSpan MaxRetryWait { get; set; } = TimeSpan.FromSeconds(5);

    /// <summary>The longest side, in pixels, of a picture asked of the computer for the decision model.</summary>
    public int PictureSide { get; set; } = 1024;

    /// <summary>The JPEG quality asked of a computer that can write one, 1 to 100. A picture of small text reads better as PNG: 0 asks for PNG.</summary>
    public int PictureQuality { get; set; } = 80;

    /// <summary>Columns and rows of the grid a picture is read through when the provider cannot give a box.</summary>
    public int GridSide { get; set; } = 6;

    /// <summary>
    /// How many steps after the current one the decision model is asked about in the same request, to send with it
    /// when their controls are already on the screen. Zero asks about one step at a time.
    /// </summary>
    public int Ahead { get; set; } = 3;

    /// <summary>How sure the decision model must be of a later step's control for the step to be sent ahead.</summary>
    public double AheadTarget { get; set; } = 0.8;

    /// <summary>The least probability for a collecting step to keep a line.</summary>
    public double Keep { get; set; } = 0.75;

    /// <summary>At or under this, a line is dropped. Between this and <see cref="Keep"/> it is left for the bot's model.</summary>
    public double Drop { get; set; } = 0.25;

    #endregion
}
