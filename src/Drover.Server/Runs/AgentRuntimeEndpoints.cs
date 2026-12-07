namespace Drover.Server.Runs;

public static class AgentRuntimeEndpoints
{
    #region Public Methods

    public static void MapAgentRuntimeEndpoints(this RouteGroupBuilder api)
    {
        api.MapGet("/agent-runtimes", List)
            .RequireAuthorization()
            .WithName("ListAgentRuntimes")
            .WithSummary("The agent runtimes this deployment offers.");
    }

    #endregion

    #region Endpoints

    private static Ok<List<AgentRuntimeResponse>> List(AgentRuntimeCatalog catalog) =>
        TypedResults.Ok(catalog.Offered().Select(kind =>
            new AgentRuntimeResponse(kind.Kind, kind.DisplayName, kind.Capabilities, kind.BuiltInTools, kind.NeedsSandbox)).ToList());

    #endregion
}
