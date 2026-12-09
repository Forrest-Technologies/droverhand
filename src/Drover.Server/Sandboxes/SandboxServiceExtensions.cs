namespace Drover.Server.Sandboxes;

public static class SandboxServiceExtensions
{
    #region Private Fields

    /// <summary>The adapters this server is built with. Each reads and checks only its own settings.</summary>
    private static readonly SandboxAdapter[] adapters =
    [
        new("e2b", E2BSandboxProvider.HardBoundary, $"{KeySetting} (or ApiKeyFile)", HasE2BKey, AddE2B),
        new("docker", DockerSandboxProvider.HardBoundary, DockerEndpointSetting, HasDockerEndpoint, AddDocker, IsFallback: true),
    ];

    #endregion

    #region Constants

    /// <summary>
    /// Names the provider to use, by its kind in lower case, or <see cref="NoProvider"/>. Needed only when more than
    /// one provider's settings are present: unset, the server uses the one provider whose settings are there.
    /// </summary>
    public const string ProviderSetting = "Drover:Sandbox:Provider";

    /// <summary>The value of <see cref="ProviderSetting"/> that turns sandboxes off even when a key is set.</summary>
    public const string NoProvider = "none";

    public const string KeySetting = "Drover:Sandbox:E2B:ApiKey";

    public const string KeyFileSetting = "Drover:Sandbox:E2B:ApiKeyFile";

    /// <summary>The address of the Docker engine's socket proxy. compose.yaml sets it, so a default install has it.</summary>
    public const string DockerEndpointSetting = "Drover:Sandbox:Docker:Endpoint";

    private const string Section = "Drover:Sandbox:E2B";

    private const string DockerSection = "Drover:Sandbox:Docker";

    /// <summary>The longest value of <see cref="ProviderSetting"/> a start-up message repeats.</summary>
    private const int MaxShownLength = 32;

    #endregion

    #region Properties

    /// <summary>The adapters this server is built with, for a test that adds one of its own.</summary>
    internal static IReadOnlyList<SandboxAdapter> Adapters => adapters;

    #endregion

    #region Public Methods

    /// <summary>
    /// Registers the one sandbox provider the operator's settings describe, then the sandbox tools and the sweep, and
    /// nothing when there is none: a server without a provider has no sandboxes, which is not an error. Unless
    /// <see cref="ProviderSetting"/> names one, the provider is the one whose own settings are present; two present
    /// stop the server and ask for the setting, except that Docker, which a default install configures, gives way to a
    /// provider with a key: with an E2B key and a Docker endpoint, the server uses E2B. A named provider whose settings are missing, an unknown name, or a
    /// named provider the deployment policy's <see cref="DeploymentPolicy.SandboxAdapters"/> leaves out stops the
    /// server, naming the setting and never a key. A detected provider the rule leaves out is not registered.
    /// </summary>
    /// <remarks>
    /// The E2B key is read from <c>Drover:Sandbox:E2B:ApiKey</c>, or from the file <c>Drover:Sandbox:E2B:ApiKeyFile</c>
    /// names (a container secret), and held only in the adapter's options in memory: never in the database, the
    /// vault, a response, or the log. A key that is plainly not an E2B key stops the server, naming the setting and
    /// never the value.
    /// </remarks>
    public static IServiceCollection AddDroverSandboxes(this IServiceCollection services, IConfiguration configuration, DeploymentPolicy policy) =>
        services.AddDroverSandboxes(configuration, policy, adapters);

    /// <summary>
    /// Registers one sandbox adapter with <paramref name="register"/>, then the sandbox tools and the sweep, unless
    /// the deployment policy allows hard isolation boundaries only and the adapter does not declare one. The adapter
    /// declares its boundary as a constant, because this runs before any provider object exists.
    /// </summary>
    public static IServiceCollection AddSandboxProvider(
        this IServiceCollection services,
        DeploymentPolicy policy,
        bool hardBoundary,
        Action<IServiceCollection> register)
    {
        if (!policy.SandboxAdapters.Allows(hardBoundary))
        {
            return services;
        }

        register(services);
        services.AddSandboxTools();

        // Retired sandboxes and interrupted creations are cleared up whether or not their bot is used again.
        services.AddSingleton<SandboxSweep>();
        services.AddHostedService<SandboxSweeper>();
        return services;
    }

    #endregion

    #region Choosing The Provider

    /// <summary>As the public overload, choosing among <paramref name="known"/>, so a test can add an adapter.</summary>
    internal static IServiceCollection AddDroverSandboxes(
        this IServiceCollection services,
        IConfiguration configuration,
        DeploymentPolicy policy,
        IReadOnlyList<SandboxAdapter> known)
    {
        // Registered first, so it runs before the sweep: a second provider would otherwise be used silently.
        services.AddHostedService<SandboxProviderStartupCheck>();

        if (configuration[ProviderSetting]?.Trim() is not { Length: > 0 } named)
        {
            return Detected(known, configuration) switch
            {
                [] => services,
                [var only] => services.AddSandboxProvider(policy, only.HardBoundary, adapter => only.Register(adapter, configuration)),
                _ => throw new InvalidOperationException(
                    $"Two sandbox provider keys are set. Set {ProviderSetting} to the one to use."),
            };
        }

        if (string.Equals(named, NoProvider, StringComparison.OrdinalIgnoreCase))
        {
            return services;
        }

        var chosen = known.FirstOrDefault(adapter => string.Equals(adapter.Kind, named, StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidOperationException(
                $"{ProviderSetting} is {Shown(named)}, which is not a sandbox provider this server has. Use one of: {string.Join(", ", known.Select(adapter => adapter.Kind).Append(NoProvider))}.");

        if (!chosen.IsSetUp(configuration))
        {
            throw new InvalidOperationException($"{ProviderSetting} is {chosen.Kind}, but {chosen.RequiredSetting} is not set.");
        }

        return policy.SandboxAdapters.Allows(chosen.HardBoundary)
            ? services.AddSandboxProvider(policy, chosen.HardBoundary, adapter => chosen.Register(adapter, configuration))
            : throw new InvalidOperationException(
                $"{ProviderSetting} is {chosen.Kind}, but this deployment's {nameof(DeploymentPolicy.SandboxAdapters)} rule is {policy.SandboxAdapters}, which leaves out a provider without a hard isolation boundary. Name a provider with one, or {NoProvider}.");
    }

    /// <summary>
    /// The providers whose settings are present. A fallback provider counts only when no other one is set up, because
    /// the install gives it its settings whether or not the operator chose it.
    /// </summary>
    private static List<SandboxAdapter> Detected(IReadOnlyList<SandboxAdapter> known, IConfiguration configuration)
    {
        var present = known.Where(adapter => adapter.IsSetUp(configuration)).ToList();

        return present.Any(adapter => !adapter.IsFallback) ? [.. present.Where(adapter => !adapter.IsFallback)] : present;
    }

    /// <summary>
    /// The value as the operator wrote it when it can only be a name, quoted; otherwise words that repeat none of it,
    /// since a value of another shape may be a key pasted into the wrong setting.
    /// </summary>
    private static string Shown(string value) =>
        value.Length <= MaxShownLength && value.All(character => char.IsAsciiLetterOrDigit(character) || character == '-')
            ? $"\"{value}\""
            : "set to a value that is not a provider name";

    #endregion

    #region E2B

    private static bool HasE2BKey(IConfiguration configuration) =>
        !string.IsNullOrWhiteSpace(configuration[KeySetting]) || !string.IsNullOrWhiteSpace(configuration[KeyFileSetting]);

    private static void AddE2B(IServiceCollection services, IConfiguration configuration)
    {
        var key = ReadKey(configuration);
        var section = configuration.GetSection(Section);
        services.AddE2BSandboxProvider(options =>
        {
            options.ApiKey = key;
            options.Domain = section["Domain"] is { Length: > 0 } domain ? domain : options.Domain;
            options.Template = section["Template"] is { Length: > 0 } template ? template : options.Template;
            options.DesktopTemplate = section["DesktopTemplate"] is { Length: > 0 } desktop ? desktop : options.DesktopTemplate;
        });
    }

    private static string ReadKey(IConfiguration configuration)
    {
        var value = configuration[KeySetting];
        var path = configuration[KeyFileSetting];

        var key = (string.IsNullOrWhiteSpace(value), string.IsNullOrWhiteSpace(path)) switch
        {
            (false, false) => throw new InvalidOperationException(
                $"Both {KeySetting} and {KeyFileSetting} are set. Give the sandbox provider key one way only."),
            (false, true) => value!.Trim(),
            _ => ReadKeyFile(path!),
        };

        return E2BOptions.IsWellFormedKey(key)
            ? key
            : throw new InvalidOperationException(
                $"{(string.IsNullOrWhiteSpace(value) ? KeyFileSetting : KeySetting)} does not hold an E2B API key, which starts with e2b_. Correct the setting, or remove it to run without sandboxes.");
    }

    private static string ReadKeyFile(string path) =>
        File.Exists(path)
            ? File.ReadAllText(path).Trim()
            : throw new InvalidOperationException($"{KeyFileSetting} must name a readable file holding the sandbox provider key.");

    #endregion

    #region Docker

    private static bool HasDockerEndpoint(IConfiguration configuration) => !string.IsNullOrWhiteSpace(configuration[DockerEndpointSetting]);

    private static void AddDocker(IServiceCollection services, IConfiguration configuration)
    {
        var section = configuration.GetSection(DockerSection);

        void Configure(DockerOptions options)
        {
            options.Endpoint = section["Endpoint"]!.Trim();
            options.Image = section["Image"] is { Length: > 0 } image ? image : options.Image;
            options.Runtime = section["Runtime"] ?? options.Runtime;
            options.DesktopImage = section["DesktopImage"]?.Trim() ?? options.DesktopImage;
            options.MemoryMb = ReadNumber(section, "MemoryMb", options.MemoryMb, int.TryParse);
            options.DesktopMemoryMb = ReadNumber(section, "DesktopMemoryMb", options.DesktopMemoryMb, int.TryParse);
            options.DesktopSharedMemoryMb = ReadNumber(section, "DesktopSharedMemoryMb", options.DesktopSharedMemoryMb, int.TryParse);
            options.Cpus = ReadNumber(section, "Cpus", options.Cpus, double.TryParse);
            options.PidsLimit = ReadNumber(section, "PidsLimit", options.PidsLimit, int.TryParse);
        }

        var broker = BrokerOptions(configuration);
        var listen = broker.Listen ?? true;

        void ConfigureWithProxy(DockerOptions options)
        {
            Configure(options);
            options.EgressPort = listen ? broker.Port : 0;
            options.Subnet = section["Subnet"] is { Length: > 0 } subnet ? subnet : options.Subnet;
            options.ServerContainer = section["ServerContainer"] is { Length: > 0 } server ? server : options.ServerContainer;
        }

        services.AddDockerSandboxProvider(ConfigureWithProxy, _ => OutboundHttp.CreateOperatorHandler());

        // The engine's address is the operator's own setting, so it is reached on a private address (such as the gate
        // beside the server) even where the deployment forbids private addresses for spaces and bots.
        services.TryAddTransient<OperatorAddressHandler>();
        services.AddHttpClient(DockerSandboxProvider.ClientName).AddHttpMessageHandler<OperatorAddressHandler>();

        // Docker reaches the proxy over a private network on the same host, so it needs no setting, certificate or address.
        if (listen)
        {
            services.AddEgressProxy(configuration);
            services.AddHostedService<DockerNetworkSettler>();
            services.AddSingleton(new SandboxNetworkGuard.Range(ConfiguredSubnet(section)));
        }
    }

    private static string ConfiguredSubnet(IConfigurationSection section) =>
        section["Subnet"] is { Length: > 0 } subnet ? subnet : new DockerOptions().Subnet;

    private static CredentialBrokerOptions BrokerOptions(IConfiguration configuration)
    {
        CredentialBrokerOptions options = new();
        configuration.GetSection(CredentialBrokerOptions.Section).Bind(options);
        options.Validate();

        return options;
    }

    /// <summary>
    /// The egress proxy sandboxes send their web traffic through: the token check, the lookup of the sandbox's network
    /// rules, and the listener. It serves nothing else, and runs only where a provider locks egress to it.
    /// </summary>
    internal static IServiceCollection AddEgressProxy(this IServiceCollection services, IConfiguration configuration)
    {
        _ = BrokerOptions(configuration);
        services.AddOptions<CredentialBrokerOptions>().Bind(configuration.GetSection(CredentialBrokerOptions.Section));
        services.TryAddSingleton<IEgressTokens, EgressTokens>();
        services.TryAddSingleton<SandboxEgressDirectory>();
        services.TryAddSingleton<EgressUsage>();
        services.TryAddSingleton(provider => new EgressProxy(
            provider.GetRequiredService<SandboxEgressDirectory>().Find,
            provider.GetRequiredService<IOptions<CredentialBrokerOptions>>(),
            provider.GetRequiredService<IOptions<DeploymentPolicyOptions>>(),
            provider.GetRequiredService<EgressUsage>(),
            provider.GetRequiredService<TimeProvider>(),
            provider.GetRequiredService<ILogger<EgressProxy>>()));
        services.AddHostedService<CredentialBrokerListener>();

        return services;
    }

    private static T ReadNumber<T>(IConfigurationSection section, string name, T fallback, TryParse<T> parse)
        where T : struct =>
        section[name] is not { Length: > 0 } text
            ? fallback
            : parse(text, CultureInfo.InvariantCulture, out var value)
                ? value
                : throw new InvalidOperationException($"{DockerSection}:{name} must be a number. Correct the setting, or remove it to use the default.");

    private delegate bool TryParse<T>(string text, IFormatProvider provider, out T value);

    #endregion

    #region Nested Types

    /// <summary>
    /// One sandbox adapter the server can use: its kind, whether it declares a hard isolation boundary, the setting
    /// it cannot run without, whether its settings are present, and how it registers after checking them. A fallback is
    /// used only when no other provider's settings are present.
    /// </summary>
    internal sealed record SandboxAdapter(
        string Kind,
        bool HardBoundary,
        string RequiredSetting,
        Func<IConfiguration, bool> IsSetUp,
        Action<IServiceCollection, IConfiguration> Register,
        bool IsFallback = false);

    #endregion
}
