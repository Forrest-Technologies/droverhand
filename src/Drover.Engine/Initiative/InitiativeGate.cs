namespace Drover.Engine.Initiative;

/// <summary>
/// What a planning pass may do, by the person's level. It is code in the run's own tool filter, never words in a
/// prompt: it decides which tools a pass is offered and what each call needs, on top of the bot's grants, which only
/// ever narrow further. A run that is not a planning pass has no gate.
/// </summary>
/// <remarks>
/// <list type="bullet">
/// <item><c>suggest</c>: read tools and the plan tools are offered, nothing else.</item>
/// <item><c>draft</c>: reads, plan tools and connected tools keep their grant. Other built-in actions ask a person.</item>
/// <item><c>act</c>: the grants decide every call. After the pass has read untrusted text, every other call asks a
/// person too, unless the person chose to allow them.</item>
/// </list>
/// What a person chose not to let a pass read (<see cref="InitiativeSource"/>) is left out of what it is offered.
/// </remarks>
public sealed record InitiativeGate(
    InitiativeLevel Level,
    IReadOnlyList<InitiativeSource> Sources,
    UntrustedAction ActAfterUntrusted)
{
    #region Public Methods

    public static InitiativeGate For(BotInitiative settings) =>
        new(settings.Level, settings.Sources, settings.ActAfterUntrusted);

    /// <summary>Whether the pass is offered the tool at all. A tool it is not offered is never sent to the model.</summary>
    public bool Offers(RunTool tool)
    {
        if (PlanTools.IsPlanTool(tool.Tool.Name))
        {
            return true;
        }

        if (MemoryTools.IsMemoryTool(tool.Tool.Name))
        {
            return Sources.Contains(InitiativeSource.Notes) && (IsRead(tool) || Level is not InitiativeLevel.Suggest);
        }

        if (IsRead(tool))
        {
            return Sources.Contains(InitiativeSource.ToolReads);
        }

        return Level is InitiativeLevel.Draft or InitiativeLevel.Act;
    }

    /// <summary>What the pass may do with the tool right now, given the grant: never more than the grant allows.</summary>
    public GrantEffect EffectFor(RunTool tool, GrantEffect granted, bool tainted)
    {
        if (granted is GrantEffect.Deny || !Offers(tool))
        {
            return GrantEffect.Deny;
        }

        if (IsRead(tool) || PlanTools.IsPlanTool(tool.Tool.Name))
        {
            return granted;
        }

        return Level switch
        {
            InitiativeLevel.Draft when tool.Tool.SourceKind is ToolSourceKind.Mcp => granted,
            InitiativeLevel.Draft => GrantEffect.Ask,
            InitiativeLevel.Act when tainted && ActAfterUntrusted is UntrustedAction.Ask => GrantEffect.Ask,
            InitiativeLevel.Act => granted,
            _ => GrantEffect.Deny,
        };
    }

    /// <summary>
    /// True when a call of the tool may have to ask a person later in the run, although it need not now: at the act
    /// level the answer depends on whether the run has read untrusted text by then. The run builds such a tool as one
    /// that can be held for approval, because the framework stops for an approval only on tools marked for it when the
    /// agent is built.
    /// </summary>
    public bool MayAskLater(RunTool tool) =>
        Level is InitiativeLevel.Act
        && ActAfterUntrusted is UntrustedAction.Ask
        && Offers(tool)
        && !IsRead(tool)
        && !PlanTools.IsPlanTool(tool.Tool.Name);

    #endregion

    #region Private Methods

    private static bool IsRead(RunTool tool) => tool.Sensitivity is ToolSensitivity.Read;

    #endregion
}
