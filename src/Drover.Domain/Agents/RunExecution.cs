namespace Drover.Domain.Agents;

/// <summary>Everything the runtime needs to run one step of a run, all in Drover's own types.</summary>
public sealed record RunExecution
{
    #region Properties

    public required Guid RunId { get; init; }

    /// <summary>The worker that holds the lease covering this execution. A child uses its root's lease.</summary>
    public string LeaseWorker { get; init; } = "";

    /// <summary>The attempt that lease was claimed at.</summary>
    public int LeaseAttempt { get; init; }

    public required Guid SpaceId { get; init; }

    public required Guid ThreadId { get; init; }

    /// <summary>
    /// The message that started this run, including an already placed first post whose run id is null.
    /// </summary>
    public Guid? TriggerMessageId { get; init; }

    /// <summary>The human the run acts for. Every read and write of the run's data is made as this user.</summary>
    public required Guid PrincipalUserId { get; init; }

    public required BotDefinition Bot { get; init; }

    /// <summary>The granted tools only. A tool with no grant is never in this list, so it never reaches the model.</summary>
    public required IReadOnlyList<ToolDefinition> Tools { get; init; }

    /// <summary>
    /// The most tools the model is shown by name. Past it the built-in tools stay listed with the tool servers' tools
    /// that fit, and the model finds and calls the rest through <c>tools_find</c> and <c>tools_use</c>. Zero lists
    /// every tool.
    /// </summary>
    public int DirectToolLimit { get; init; }

    /// <summary>The most tools one <c>tools_find</c> search returns.</summary>
    public int ToolFindLimit { get; init; } = 10;

    /// <summary>
    /// How many tool servers' tools stay listed when a run is past <see cref="DirectToolLimit"/>, even when the built-in
    /// tools fill the limit on their own: the ones this bot used most recently, then the ones that best match
    /// <see cref="ToolQuery"/>. They are the tools the model most likely needs, so most runs need no lookup at all.
    /// </summary>
    public int LikelyToolCount { get; init; }

    /// <summary>The tools this bot called lately, most recent first. Built-in tools may be among them.</summary>
    public IReadOnlyList<Guid> RecentToolIds { get; init; } = [];

    /// <summary>What the person asked for in the message that started the run, to pick likely tools by. Null for none.</summary>
    public string? ToolQuery { get; init; }

    /// <summary>
    /// How long a tool result from an earlier run in the thread may be before the model is given only its opening.
    /// This run's own results are always given whole. Zero gives every result whole.
    /// </summary>
    public int EarlierToolResultCharacters { get; init; }

    /// <summary>
    /// How long a result of this run's own tools may be before the model is given its opening and its end, with a note
    /// to read the rest through <c>tool_result_read</c>. Decided once per result, so the model sees one version of it on
    /// every call. Zero gives every result whole and offers no reader.
    /// </summary>
    public int ToolResultSpillCharacters { get; init; }

    /// <summary>
    /// The model the bot talks to, already built for the bot's connection. The engine owns it: it counts steps and
    /// records usage around every call, and disposes it when the step ends.
    /// </summary>
    public IModelChatClient? Model { get; init; }

    /// <summary>
    /// The notes the bot keeps about the run's person, given to the model as reference material. Null when the run
    /// is given none: memory is off, no memory tool is granted, or the conversation is not private to that person.
    /// </summary>
    public RecalledMemory? Memory { get; init; }

    /// <summary>The person's private game plan for this bot. Null when initiative is off or the conversation is shared.</summary>
    public RecalledPlan? Plan { get; init; }

    /// <summary>Recent private main chat as quoted JSON for a planning pass only.</summary>
    public string? PlanningContext { get; init; }

    /// <summary>
    /// What the configured memory service recalled about the run's person for this bot, given as reference material.
    /// Null when no memory service is active, memory is off, the conversation is not private, or recall failed.
    /// </summary>
    public RecalledServiceMemory? ServiceMemory { get; init; }

    /// <summary>
    /// The project this conversation belongs to, read with the bot. Null when the conversation is in no project, or
    /// that project is gone. Its instructions are a separate source and grant nothing by themselves.
    /// </summary>
    public ProjectBrief? Project { get; init; }

    /// <summary>
    /// The space's enabled instruction blocks, in order, read with the bot. Empty when the bot ignores them, the
    /// space has none, or the run is one that takes no project either. Added after the project's instructions.
    /// </summary>
    public IReadOnlyList<InstructionBlock> SpaceInstructions { get; init; } = [];

    /// <summary>
    /// The style of the person the run acts for, or the space's default when they have none. Null when neither is
    /// set. Added after every other instruction.
    /// </summary>
    public string? OutputStyle { get; init; }

    /// <summary>Answers to whatever the run was waiting on.</summary>
    public IReadOnlyList<PendingResponse> Responses { get; init; } = [];

    #endregion
}
