namespace Drover.Engine.Connectors;

/// <summary>
/// A person's answer to the once-per-conversation card of a <c>local.*</c> call, inside the answer's own transaction.
/// The card is for the computer's folders or for its screen, by the tool that asked, and its answer covers that and
/// never the other. Allow records the approval of that computer for the root bot in the root conversation and
/// approves every other held call of the same kind and computer in the same run tree. Not now records nothing and
/// denies them all, so the next call asks again. Both are audited.
/// </summary>
public sealed class LocalApprovals(
    ConnectorRepository connectors,
    ToolCallRepository toolCalls,
    ThreadRepository threads,
    RunEventRepository events,
    AuditLog audit)
{
    #region Constants

    public const string Declined = "The person did not let bots work on that computer in this conversation.";

    public const string ScreenDeclined = "The person did not let bots use the screen of that computer in this conversation.";

    #endregion

    #region Public Methods

    /// <summary>What a tool's once-per-conversation card asks for, or null for a tool that has none.</summary>
    public static ConnectorApprovalScope? ScopeOf(string toolName) =>
        LocalScreenTools.IsScreenTool(toolName) ? ConnectorApprovalScope.Screen
        : LocalTools.IsLocalTool(toolName) ? ConnectorApprovalScope.Folder
        : null;

    /// <summary>
    /// Settles the answer for <paramref name="answered"/> and returns the other calls it answered. Runs in the
    /// tenant scope of the person who answered, who is the run's own person: only they may answer a local call.
    /// </summary>
    public async Task<IReadOnlyList<ToolCall>> Settle(
        ToolCall answered,
        Run root,
        bool approved,
        Guid userId,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        if (ScopeOf(answered.ToolName) is not { } scope)
        {
            return [];
        }

        var name = ComputerName(answered.Arguments);
        var computer = name is null
            ? null
            : (await connectors.ListPaired(cancellationToken))
                .FirstOrDefault(connector => string.Equals(connector.Name, name, StringComparison.OrdinalIgnoreCase));

        if (computer is null)
        {
            return [];
        }

        // A computer that stopped offering its screen while the card waited took its screen approvals with it, and
        // gets no new one: the calls this answer lets go find no screen, and are refused.
        if (approved && (scope is not ConnectorApprovalScope.Screen || computer.Screen is not null))
        {
            await Approve(computer, root, scope, userId, now, cancellationToken);
        }
        else if (!approved)
        {
            audit.Record(
                userId,
                "connector.approval_denied",
                AuditTargets.Connector,
                computer.Id,
                before: null,
                after: AuditLog.Snapshot(new { ThreadId = root.ThreadId, BotId = root.BotId, Scope = ScopeName(scope) }));
        }

        var siblings = (await toolCalls.ListPendingInTree(root.Id, cancellationToken))
            .Where(call => call.Id != answered.Id
                && ScopeOf(call.ToolName) == scope
                && string.Equals(ComputerName(call.Arguments), computer.Name, StringComparison.OrdinalIgnoreCase))
            .ToList();

        // Allowing narrows nothing a rule asked about: a sibling a rule held keeps its own card.
        if (approved)
        {
            var ruled = await RuledCalls(siblings, cancellationToken);
            siblings = [.. siblings.Where(sibling => !ruled.Contains(sibling.Id))];
        }

        foreach (var sibling in siblings)
        {
            sibling.DecidedByUserId = userId;
            sibling.DecidedAt = now;

            if (approved)
            {
                sibling.Status = ToolCallStatus.Approved;
            }
            else
            {
                ToolDecisions.Deny(sibling, scope is ConnectorApprovalScope.Screen ? ScreenDeclined : Declined, now);
            }
        }

        return siblings;
    }

    #endregion

    #region Private Methods

    private async Task<HashSet<Guid>> RuledCalls(IReadOnlyList<ToolCall> calls, CancellationToken cancellationToken)
    {
        HashSet<Guid> ruled = [];

        foreach (var runId in calls.Select(call => call.RunId).Distinct())
        {
            foreach (var fired in await events.ListEventsOfRun(runId, [RunEventTypes.RuleFired], cancellationToken))
            {
                if (fired.Data.Deserialize<RuleFired>(JsonSerializerOptions.Web) is { ToolCallId: { } id })
                {
                    ruled.Add(id);
                }
            }
        }

        return ruled;
    }

    private async Task Approve(
        Connector computer,
        Run root,
        ConnectorApprovalScope scope,
        Guid userId,
        DateTimeOffset now,
        CancellationToken cancellationToken)
    {
        var thread = await threads.FindThread(root.ThreadId, cancellationToken);
        var shared = thread is null || thread.AudienceUserId != root.PrincipalUserId;
        var existing = await connectors.GetApproval(computer.Id, root.ThreadId, root.BotId, scope, cancellationToken);

        if (existing is null)
        {
            connectors.AddApproval(new ConnectorThreadApproval
            {
                SpaceId = root.SpaceId,
                AudienceUserId = root.PrincipalUserId,
                ConnectorId = computer.Id,
                ThreadId = root.ThreadId,
                BotId = root.BotId,
                Scope = scope,
                ApprovedBy = userId,
                ApprovedAt = now,
                ApprovedShared = shared,
            });
        }
        else if (shared)
        {
            existing.ApprovedShared = true;
        }

        audit.Record(
            userId,
            "connector.approved",
            AuditTargets.Connector,
            computer.Id,
            before: null,
            after: AuditLog.Snapshot(new { ThreadId = root.ThreadId, BotId = root.BotId, Shared = shared, Scope = ScopeName(scope) }));
    }

    private static string ScopeName(ConnectorApprovalScope scope) => scope is ConnectorApprovalScope.Screen ? "screen" : "folder";

    private static string? ComputerName(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Object
        && arguments.TryGetProperty("computer", out var value)
        && value.ValueKind is JsonValueKind.String
            ? value.GetString()
            : null;

    #endregion
}
