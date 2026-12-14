namespace Drover.Agents.Runtime;

/// <summary>
/// Builds a framework agent that runs under Drover's governance: the run's granted tools, each call through the tool
/// gate, capabilities checked for name clashes, telemetry without message content. The runtime builds every bot
/// this way, and so does anything that puts a bot into a team.
/// </summary>
public static class GovernedAgentBuilder
{
    #region Public Methods

    public static AIAgent AsGovernedAgent(
        this IChatClient chatClient,
        RunContext run,
        ChatClientAgentOptions options,
        ILoggerFactory loggerFactory)
    {
        var tools = run.Execution.Tools.Select(definition => ToTool(definition, run)).ToList();
        var split = ListedTools.Split(run.Execution.Tools, run.Execution.DirectToolLimit, run.Execution.LikelyToolCount, Preferred(run.Execution, tools));
        HashSet<string> unlisted = [.. split.Lookup.Select(definition => definition.Name)];
        run.NoteUnlisted(unlisted);
        var lookup = unlisted.Count == 0
            ? null
            : new ToolLookup(
                [.. tools.Where(tool => unlisted.Contains(tool.Name)).OfType<AIFunction>()],
                tools.Where(tool => !unlisted.Contains(tool.Name)).Select(tool => tool.Name),
                run.Execution.ToolFindLimit);
        // A long result of this run's own tools is given shortened, and this reads the rest of it. A run with no tools
        // has no results to read, and is offered nothing.
        List<AITool> metaTools =
            [.. lookup?.MetaTools ?? [], .. run.Execution.ToolResultSpillCharacters > 0 && tools.Count > 0 ? [new ToolResultReader(run)] : Array.Empty<AITool>()];
        RejectDuplicateNames([.. tools.Select(tool => tool.Name), .. metaTools.Select(tool => tool.Name)]);

        options.Id ??= run.Execution.Bot.BotId.ToString("N");
        options.Name ??= run.Execution.Bot.Name;
        options.ChatOptions ??= new ChatOptions();
        options.ChatOptions.Instructions ??= run.Execution.Bot.Instructions;
        options.ChatOptions.ModelId ??= run.Execution.Bot.Model;
        // Every tool stays in the framework's list, so the function middleware wraps it and each call passes the gate.
        // Past the run's limit, ToolLookupChatClient leaves the unlisted ones out of what the model is sent.
        options.ChatOptions.Tools = [.. tools, .. metaTools];
        List<string> catalogNames = [.. tools.Select(tool => tool.Name), .. metaTools.Select(tool => tool.Name)];
        options.AIContextProviders = [.. (options.AIContextProviders ?? []).Select(provider => new CapabilityGuard(provider, catalogNames))];

        var gate = new ToolGate(run, loggerFactory.CreateLogger<ToolGate>());
        // Rules about replies go between the tool loop and the model, so every model call's answer passes them. A
        // tool's picture and the bot's notes are added below them, after the framework has handed the call's messages
        // to history, so neither is ever stored.
        var agent = new UnusableToolText(
            new ReplyRules(new TransientImages(WithContext(lookup is null ? chatClient : new ToolLookupChatClient(chatClient, lookup), run), run), run.Governor))
            .AsAIAgent(options, loggerFactory);

        // Keep ChatClientAgent's own middleware ordering. In particular, its per-call history decorator must stay
        // inside the function loop for providers that manage conversation history on the server.
        if (agent.GetService<FunctionInvokingChatClient>() is { } invocation)
        {
            invocation.MaximumIterationsPerRequest = int.MaxValue;
        }

        return agent
            .AsBuilder()
            .Use(gate.Invoke)
            .UseOpenTelemetry(AgentRuntime.TelemetrySource, telemetry => telemetry.EnableSensitiveData = false)
            .Build();
    }

    /// <summary>Throws when two tools in one run share a name.</summary>
    public static void RejectDuplicateNames(IEnumerable<string> names)
    {
        var duplicates = names.GroupBy(name => name, StringComparer.Ordinal).Where(group => group.Count() > 1).Select(group => group.Key).ToList();

        if (duplicates.Count > 0)
        {
            throw new InvalidOperationException(
                $"Two tools in this run are named {string.Join(", ", duplicates)}. Tool names must be unique, because the model calls tools by name.");
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The tool servers' tools most likely needed in this run, best first: those the bot used lately, then those that
    /// match the person's message best. Only asked for when the run has more tools than it lists.
    /// </summary>
    private static List<Guid> Preferred(RunExecution execution, IReadOnlyList<AITool> tools)
    {
        if (execution.DirectToolLimit <= 0 || execution.Tools.Count <= execution.DirectToolLimit || execution.LikelyToolCount <= 0)
        {
            return [];
        }

        var server = execution.Tools.Where(tool => tool.DefinedByServer).ToDictionary(tool => tool.Name, StringComparer.Ordinal);
        List<Guid> preferred = [.. execution.RecentToolIds.Where(id => server.Values.Any(tool => tool.ToolId == id))];

        if (!string.IsNullOrWhiteSpace(execution.ToolQuery))
        {
            var index = new ToolIndex(tools.OfType<AIFunction>().Where(tool => server.ContainsKey(tool.Name)));
            preferred.AddRange(index.Search(execution.ToolQuery, null, execution.LikelyToolCount).Select(tool => server[tool.Name].ToolId));
        }

        return preferred;
    }

    /// <summary>
    /// The chat client that gives every model call the added instructions and the notes, through the framework's
    /// context provider pipeline. Below the per-service-call history persistence, so each call in the tool loop has
    /// them and history never stores them. A run with none of them is given the inner client unchanged.
    /// </summary>
    private static IChatClient WithContext(IChatClient chatClient, RunContext run)
    {
        var execution = run.Execution;
        List<AIContextProvider> sources = [];

        // Each recall provider prepends a user message. Keep the order of the former outer-to-inner
        // decorators so the model sees service facts, notes, the planning excerpt, then the plan.
        if (execution.Plan is { } plan)
        {
            sources.Add(new PlanRecall(plan));
        }

        if (execution.PlanningContext is { } excerpt)
        {
            sources.Add(new PlanningRecall(excerpt));
        }

        if (execution.Memory is { } memory)
        {
            sources.Add(new NoteRecall(memory));
        }

        if (execution.ServiceMemory is { } serviceMemory)
        {
            sources.Add(new ServiceRecall(serviceMemory));
        }

        if (execution.Project is { Instructions.Length: > 0 } project)
        {
            sources.Add(new ProjectInstructionSource(project));
        }

        if (execution.SpaceInstructions.Count > 0)
        {
            sources.Add(new SpaceInstructionSource(execution.SpaceInstructions));
        }

        if (execution.OutputStyle is { Length: > 0 } style)
        {
            sources.Add(new PersonStyleSource(style));
        }

        return sources.Count == 0
            ? chatClient
            : chatClient.AsBuilder().UseAIContextProviders([.. sources]).Build();
    }

    private static AITool ToTool(ToolDefinition definition, RunContext run)
    {
        var function = new GovernedToolFunction(definition, run);
        return definition.RequiresApproval ? new ApprovalRequiredAIFunction(function) : function;
    }

    #endregion
}
