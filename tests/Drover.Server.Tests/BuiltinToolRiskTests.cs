namespace Drover.Server.Tests;

/// <summary>
/// Every built-in tool the server registers carries a risk mark, so the "ask before risky actions" level never meets a
/// tool nobody classified. A new built-in fails here until its factory sets <see cref="BuiltinTool.Risk"/>.
/// </summary>
public sealed class BuiltinToolRiskTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    /// <summary>Tools that still ask a person at the middle level: they leave the space, cost money, delete, or set up unattended work.</summary>
    private static readonly string[] risky =
    [
        "phone.call", "phone.guide", "image.create", "crew.add", "crew.change", "crew.remove", "memory.forget",
        "routine.manage_own", "routine.manage_descendant",
        "rule.manage_own", "rule.add_for_descendant", "rule.change_for_descendant",
        "sandbox.run", "sandbox.share_file", "computer.click", "computer.type",
    ];

    /// <summary>Tools that run unasked at the middle level: a bot they start is gated by its own level, and the web tools follow their own setting.</summary>
    private static readonly string[] contained =
    [
        "conversation.read", "conversation.search",
        "time.now", "delegate", "message_bot", "web.fetch", "web.search", "memory.save", "memory.list",
        "plan.read", "plan.update", "routine.list", "rule.list", "crew.list", "phone.status", "phone.transcript", "conversation.show",
    ];

    #endregion

    #region Overrides

    protected override IReadOnlyDictionary<string, string?> Settings => new Dictionary<string, string?>(base.Settings)
    {
        ["Drover:WebSearch:SearXng:BaseUrl"] = "http://127.0.0.1:9",
    };

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));
        services.AddSingleton<ISandboxProvider>(new MemorySandboxProvider());
        services.AddSandboxTools();
    }

    #endregion

    #region Rules

    [Fact]
    public void Every_built_in_tool_is_marked_contained_or_risky()
    {
        var tools = Services.GetServices<BuiltinTool>().ToList();

        tools.Select(tool => tool.Name).Should().Contain(risky).And.Contain(contained);
        tools.Where(tool => tool.Risk is not (ToolRisk.Contained or ToolRisk.Risky)).Select(tool => tool.Name)
            .Should().BeEmpty("every built-in tool states whether the middle approval level still asks a person before it");
    }

    [Fact]
    public void Tools_that_leave_the_space_cost_money_delete_or_set_up_unattended_work_are_risky()
    {
        var byName = Services.GetServices<BuiltinTool>().ToDictionary(tool => tool.Name, tool => tool.Risk);

        risky.Should().OnlyContain(name => byName[name] == ToolRisk.Risky);
        contained.Should().OnlyContain(name => byName[name] == ToolRisk.Contained);
        byName.Where(pair => pair.Key.StartsWith("sandbox.", StringComparison.Ordinal) || pair.Key.StartsWith("computer.", StringComparison.Ordinal))
            .Should().OnlyContain(pair => pair.Value == ToolRisk.Risky, "the bot's computer always asks at the middle level");
    }

    #endregion
}
