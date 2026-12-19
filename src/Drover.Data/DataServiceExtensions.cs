namespace Drover.Data;

public static class DataServiceExtensions
{
    #region Public Methods

    /// <summary>
    /// Registers the context for serving requests and jobs. The connection string must name the application role,
    /// <c>drover_app</c>. The context is scoped, not pooled: a pooled context shares its interceptors across
    /// scopes, and these interceptors belong to one scope's <see cref="TenantContext"/>. Connections are still
    /// pooled by Npgsql.
    /// </summary>
    public static IServiceCollection AddDroverData(this IServiceCollection services, string appConnectionString)
    {
        services.AddScoped<TenantContext>();
        services.AddScoped<TenantScope>();
        services.AddScoped<TenantTransactionInterceptor>();
        services.AddScoped<TenantGuardInterceptor>();
        services.AddScoped<SpaceStampInterceptor>();
        services.AddScoped<AccountRepository>();
        services.AddScoped<SessionRepository>();
        services.AddScoped<PushRepository>();
        services.AddScoped<ExpoPushRepository>();
        services.AddScoped<AppearanceRepository>();
        services.AddScoped<InstructionRepository>();
        services.AddScoped<FileRepository>();
        services.AddScoped<MemoryRepository>();
        services.AddScoped<InitiativeRepository>();
        services.AddScoped<OutreachRepository>();
        services.AddScoped<MemoryForgetRepository>();
        services.AddScoped<ServerHealthRepository>();
        services.AddScoped<SecretRepository>();
        services.AddScoped<ModelConnectionRepository>();
        services.AddScoped<DecisionConnectionRepository>();
        services.AddScoped<PhoneConnectionRepository>();
        services.AddScoped<PhoneCallRepository>();
        services.AddScoped<ModelConnectionCredentialRepository>();
        services.AddScoped<ModelFavoriteRepository>();
        services.AddScoped<MessageRepository>();
        services.AddScoped<MessageReactionRepository>();
        services.AddScoped<AgentSessionRepository>();
        services.AddScoped<ToolCallRepository>();
        services.AddScoped<WorkflowCheckpointRepository>();
        services.AddScoped<RunRepository>();
        services.AddScoped<UsageRepository>();
        services.AddScoped<RunEventRepository>();
        services.AddScoped<ThreadRepository>();
        services.AddScoped<ProjectRepository>();
        services.AddScoped<BotRepository>();
        services.AddScoped<LookJobRepository>();
        services.AddScoped<ToolRepository>();
        services.AddScoped<ToolConnectionRepository>();
        services.AddScoped<BotScheduleRepository>();
        services.AddScoped<BotRuleRepository>();
        services.AddScoped<RuleSuggestionRepository>();
        services.AddScoped<SandboxSecretRepository>();
        services.AddScoped<GitAccountRepository>();
        services.AddScoped<AllowAllWindowRepository>();
        services.AddScoped<ExtensionRepository>();
        services.AddScoped<SandboxRepository>();
        services.AddScoped<ConnectorRepository>();
        services.AddScoped<ConnectorJobRepository>();
        services.AddScoped<AuditRepository>();
        services.AddSingleton(provider => new SandboxCommandLocks(appConnectionString, provider.GetRequiredService<ILogger<SandboxCommandLocks>>()));
        services.AddSingleton(provider => new SecretInputLocks(
            appConnectionString, provider.GetRequiredService<ILogger<SecretInputLocks>>()));
        services.AddSingleton(provider => new ModelCredentialLocks(appConnectionString, provider.GetRequiredService<ILogger<ModelCredentialLocks>>()));
        services.AddSingleton(provider => new RunWakeListener(appConnectionString, provider.GetRequiredService<ILogger<RunWakeListener>>()));
        services.AddDbContext<DroverDbContext>((provider, options) => options
            .UseDroverNpgsql(appConnectionString)
            .AddInterceptors(
                provider.GetRequiredService<TenantTransactionInterceptor>(),
                provider.GetRequiredService<TenantGuardInterceptor>(),
                provider.GetRequiredService<SpaceStampInterceptor>()));
        return services;
    }

    /// <summary>Stores Identity's users in <see cref="DroverDbContext"/>, so the engine need not name the context.</summary>
    public static IdentityBuilder AddDroverStores(this IdentityBuilder builder) =>
        builder.AddEntityFrameworkStores<DroverDbContext>();

    /// <summary>The provider settings every Drover context shares: PostgreSQL, snake_case names, no retries.</summary>
    public static DbContextOptionsBuilder UseDroverNpgsql(this DbContextOptionsBuilder options, string connectionString)
    {
        // The EF Core retrying execution strategy stays off, which is Npgsql's default: do not call
        // EnableRetryOnFailure. It rejects a transaction the caller started unless the caller wraps it, and it
        // replays the whole delegate, which would run a tenant transaction twice. Retries belong at the job
        // level, where the run engine already has them.
        return options
            .UseNpgsql(connectionString)
            .UseSnakeCaseNamingConvention();
    }

    #endregion
}
