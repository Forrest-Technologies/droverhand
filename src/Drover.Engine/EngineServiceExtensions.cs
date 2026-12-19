namespace Drover.Engine;

public static class EngineServiceExtensions
{
    #region Public Methods

    /// <summary>
    /// Registers Identity on Drover's own tables and the services that use it. Passwords use Identity's default
    /// hasher; an account locks after five wrong passwords for five minutes.
    /// </summary>
    public static IServiceCollection AddDroverEngine(this IServiceCollection services)
    {
        services
            .AddIdentityCore<User>(options =>
            {
                options.User.RequireUniqueEmail = true;
                options.Password.RequiredLength = 12;
                options.Password.RequireDigit = false;
                options.Password.RequireLowercase = false;
                options.Password.RequireUppercase = false;
                options.Password.RequireNonAlphanumeric = false;
                options.Lockout.AllowedForNewUsers = true;
                options.Lockout.MaxFailedAccessAttempts = 5;
                options.Lockout.DefaultLockoutTimeSpan = TimeSpan.FromMinutes(5);
            })
            .AddDroverStores();
        services.AddScoped<AccountService>();
        services.AddScoped<SessionService>();
        services.AddSingleton<SessionRevocations>();
        services.AddScoped<PasswordService>();
        services.AddScoped<SpaceService>();
        services.AddScoped<StatusService>();
        services.AddSingleton<ModelProviderCatalog>();
        services.AddOptions<DeploymentPolicyOptions>();
        services.AddOptions<MemoryOptions>();
        services.TryAddSingleton<IValidateOptions<MemoryOptions>, MemoryOptionsValidator>();
        services.TryAddSingleton<RunScopes>();
        services.TryAddSingleton<ConnectorHub>();
        services.TryAddSingleton<MemoryFeed>();
        services.TryAddSingleton<MemoryForgetRetry>();
        services.AddOptions<SandboxControlOptions>();
        services.AddOptions<FilesOptions>();
        services.TryAddScoped<PolicyService>();
        return services;
    }

    /// <summary>
    /// Registers the run engine: bots, threads, runs, the built-in tools, and the dispatcher that executes runs.
    /// Needs <c>AddDroverData</c>, an <see cref="IAgentRuntime"/>, the model providers, the secret vault, the
    /// deployment policy, and a <see cref="TimeProvider"/>. The host starts <see cref="RunDispatcher.Run"/>.
    /// </summary>
    public static IServiceCollection AddDroverRuns(this IServiceCollection services, Action<RunOptions>? configure = null)
    {
        services.AddOptions<RunOptions>().Configure(options => configure?.Invoke(options));
        services.AddBuiltinTools();
        services.AddPhoneTools();
        services.AddImageTools();
        services.AddSingleton<SandboxAvailability>();
        services.AddSingleton<SandboxControlService>();
        services.TryAddSingleton<RunScopes>();
        services.TryAddSingleton<ConnectorHub>();
        services.TryAddSingleton<MemoryFeed>();
        services.TryAddSingleton<MemoryForgetRetry>();
        services.AddSingleton<RunSignal>();
        services.AddSingleton<RunEventHub>();
        services.AddSingleton<UserSignalHub>();
        services.AddSingleton<PushNotifier>();
        services.AddSingleton<RunEventFeed>();
        services.AddSingleton<ConversationSummarizer>();
        services.AddSingleton<ScreenPreviews>();
        services.AddSingleton<RunExecutor>();

        // A space's decision model is found before every rule check; a space with none ready has its judged rules unsure.
        services.AddSingleton<SpaceDecisionModels>();
        services.AddSingleton<FindDecisionModel>(provider => provider.GetRequiredService<SpaceDecisionModels>().Find);
        services.AddScoped<DecisionConnectionService>();
        services.AddScoped<PhoneConnectionService>();
        services.AddScoped<PhoneCallService>();
        services.AddSingleton<CellularCalls>();
        services.AddSingleton<RunDispatcher>();
        services.AddScoped<ToolCatalog>();
        services.AddScoped<ToolConnectionService>();
        services.AddSingleton<ToolSignIns>();
        services.AddSingleton<ToolSignInRenewal>();
        services.AddOptions<ModelSignInOptions>();
        services.AddSingleton<ModelCredentials>();
        services.AddSingleton<ModelSignIns>();
        services.AddSingleton<ModelSignInRenewal>();
        services.AddScoped<AuditLog>();
        services.AddScoped<AllowAllService>();
        services.AddScoped<ApprovalLevelService>();
        services.AddScoped<BotService>();
        services.AddScoped<BotDefaultsService>();
        services.AddScoped<BotAvatarService>();
        services.AddScoped<ImageModelLookup>();
        services.AddScoped<BotLookGenerationService>();
        services.AddSingleton<LookJobRunner>();
        services.AddScoped<LookJobMaker>();
        services.AddScoped<LookJobService>();
        services.AddScoped<ModelFallbackService>();
        services.AddScoped<BotFileService>();
        services.AddScoped<ExtensionService>();
        services.AddScoped<ExtensionConnector>();
        services.AddScoped<GrantService>();
        services.AddScoped<ScheduleService>();
        services.AddScoped<ScheduleFiring>();
        services.AddSingleton<ScheduleRunner>();
        services.AddSingleton<RoutineCalls>();
        services.AddScoped<RuleService>();
        services.AddSingleton<RuleSuggestions>();
        services.AddScoped<SandboxSecretService>();
        services.AddScoped<ConnectorService>();
        services.AddScoped<LocalApprovals>();
        services.AddSingleton<ConnectorBroker>();
        services.AddScoped<GitAccountService>();
        services.AddSingleton<GitSignIns>();
        services.AddSingleton<GitHostAccess>();
        services.AddScoped<ThreadService>();
        services.AddScoped<ConversationForks>();
        services.AddScoped<MessageReactionService>();
        services.AddScoped<ProjectService>();
        services.AddScoped<InstructionService>();
        services.AddScoped<ConversationModels>();
        services.AddScoped<ModelFavoriteService>();
        services.AddScoped<ConversationSearchService>();
        services.AddScoped<ConversationExporter>();
        services.AddScoped<PushService>();
        services.AddScoped<ExpoPushService>();
        services.AddScoped<AppearanceService>();
        services.AddScoped<ThreadLine>();
        services.AddScoped<HandoffNotes>();
        services.AddScoped<RunService>();
        services.AddScoped<ActivityService>();
        services.AddScoped<CardAnswers>();
        services.AddScoped<UsageService>();
        services.AddScoped<InitiativeService>();
        services.AddScoped<InitiativeChecks>();
        services.AddScoped<OutreachService>();
        services.AddSingleton<InitiativeRunner>();
        services.AddScoped<ApprovalService>();
        services.AddScoped<SecretInputService>();
        services.AddScoped<FileAbilityReader>();
        services.AddSingleton<UploadCleanup>();
        services.AddSingleton<NativePictureCache>();
        services.AddScoped<FileService>();
        return services;
    }

    #endregion
}
