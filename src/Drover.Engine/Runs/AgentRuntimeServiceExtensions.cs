namespace Drover.Engine.Runs;

public static class AgentRuntimeServiceExtensions
{
    #region Public Methods

    /// <summary>Registers one kind and its factory without constructing the runtime during discovery.</summary>
    public static IServiceCollection AddAgentRuntime(
        this IServiceCollection services,
        AgentRuntimeDescriptor descriptor,
        Func<IServiceProvider, IAgentRuntime> resolve)
    {
        services.AddSingleton(new AgentRuntimeRegistration(descriptor, resolve));
        services.TryAddSingleton<AgentRuntimeCatalog>();
        return services;
    }

    #endregion
}
