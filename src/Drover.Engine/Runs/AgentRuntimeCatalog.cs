namespace Drover.Engine.Runs;

/// <summary>Registered runtime kinds, filtered by deployment policy without creating a runtime.</summary>
public sealed class AgentRuntimeCatalog
{
    #region Private Fields

    private readonly IReadOnlyDictionary<string, AgentRuntimeRegistration> registrations;

    private readonly DeploymentPolicy rules;

    #endregion

    #region Constructors

    public AgentRuntimeCatalog(IEnumerable<AgentRuntimeRegistration> registered, IOptions<DeploymentPolicyOptions> policy)
    {
        var kinds = new Dictionary<string, AgentRuntimeRegistration>(StringComparer.Ordinal);
        foreach (var registration in registered)
        {
            if (!kinds.TryAdd(registration.Descriptor.Kind, registration))
            {
                throw new InvalidOperationException($"Agent runtime kind '{registration.Descriptor.Kind}' is registered more than once.");
            }
        }

        if (!kinds.ContainsKey(AgentRuntimeDescriptor.DefaultKind))
        {
            throw new InvalidOperationException($"The default agent runtime '{AgentRuntimeDescriptor.DefaultKind}' is missing.");
        }

        registrations = kinds;
        rules = policy.Value.Rules;
    }

    #endregion

    #region Public Methods

    public IEnumerable<AgentRuntimeDescriptor> Offered() =>
        registrations.Values
            .Where(registration => rules.OffersAgentRuntime(registration.Descriptor.Kind))
            .Select(registration => registration.Descriptor)
            .OrderBy(kind => kind.Kind != AgentRuntimeDescriptor.DefaultKind)
            .ThenBy(kind => kind.Kind, StringComparer.Ordinal);

    public AgentRuntimeRegistration? Find(string kind) =>
        rules.OffersAgentRuntime(kind) && registrations.TryGetValue(kind, out var registration) ? registration : null;

    #endregion
}

/// <summary>Resolves a registered runtime from the run's service scope when it is selected.</summary>
public sealed record AgentRuntimeRegistration(AgentRuntimeDescriptor Descriptor, Func<IServiceProvider, IAgentRuntime> Resolve);
