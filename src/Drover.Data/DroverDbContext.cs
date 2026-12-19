namespace Drover.Data;

public sealed class DroverDbContext : IdentityUserContext<User, Guid, UserClaim, UserLogin, UserToken>
{
    #region Constructors

    // A traditional constructor, because a primary constructor cannot run the statement below.
    public DroverDbContext(DbContextOptions<DroverDbContext> options)
        : base(options)
    {
        // SaveChanges must never open a transaction of its own. Only a TenantScope does, so the tenant is always set.
        Database.AutoTransactionBehavior = AutoTransactionBehavior.Never;
    }

    #endregion

    #region Properties

    public DbSet<UserProfile> UserProfiles => Set<UserProfile>();

    public DbSet<UserSession> UserSessions => Set<UserSession>();

    public DbSet<Space> Spaces => Set<Space>();

    public DbSet<Membership> Memberships => Set<Membership>();

    public DbSet<Bot> Bots => Set<Bot>();

    public DbSet<BotAncestor> BotAncestors => Set<BotAncestor>();

    public DbSet<BotSandboxShare> BotSandboxShares => Set<BotSandboxShare>();

    public DbSet<BotSchedule> BotSchedules => Set<BotSchedule>();

    public DbSet<RoutineDelivery> RoutineDeliveries => Set<RoutineDelivery>();

    public DbSet<BotInitiative> BotInitiative => Set<BotInitiative>();

    public DbSet<BotPlan> BotPlans => Set<BotPlan>();

    public DbSet<OutreachItem> Outreach => Set<OutreachItem>();

    public DbSet<BotRule> BotRules => Set<BotRule>();

    public DbSet<RuleSuggestion> RuleSuggestions => Set<RuleSuggestion>();

    public DbSet<SandboxSecret> SandboxSecrets => Set<SandboxSecret>();

    public DbSet<SandboxSecretBot> SandboxSecretBots => Set<SandboxSecretBot>();

    public DbSet<GitAccount> GitAccounts => Set<GitAccount>();

    public DbSet<GitAccess> GitAccess => Set<GitAccess>();

    public DbSet<AllowAllWindow> AllowAllWindows => Set<AllowAllWindow>();

    public DbSet<ToolGrant> ToolGrants => Set<ToolGrant>();

    public DbSet<ExtensionInstall> ExtensionInstalls => Set<ExtensionInstall>();

    public DbSet<Project> Projects => Set<Project>();

    public DbSet<SpaceInstruction> SpaceInstructions => Set<SpaceInstruction>();

    public DbSet<ModelConnection> ModelConnections => Set<ModelConnection>();

    public DbSet<DecisionConnection> DecisionConnections => Set<DecisionConnection>();

    public DbSet<PhoneConnection> PhoneConnections => Set<PhoneConnection>();

    public DbSet<PhoneCall> PhoneCalls => Set<PhoneCall>();

    public DbSet<ModelConnectionCredential> ModelConnectionCredentials => Set<ModelConnectionCredential>();

    public DbSet<ModelFavorite> ModelFavorites => Set<ModelFavorite>();

    public DbSet<ModelCatalogEntry> ModelCatalog => Set<ModelCatalogEntry>();

    public DbSet<ToolConnection> ToolConnections => Set<ToolConnection>();

    public DbSet<ToolConnectionCredential> ToolConnectionCredentials => Set<ToolConnectionCredential>();

    public DbSet<OAuthFlow> OAuthFlows => Set<OAuthFlow>();

    public DbSet<Tool> Tools => Set<Tool>();

    public DbSet<LookJob> LookJobs => Set<LookJob>();

    public DbSet<ChatThread> Threads => Set<ChatThread>();

    public DbSet<Message> Messages => Set<Message>();

    public DbSet<MessageReaction> MessageReactions => Set<MessageReaction>();

    public DbSet<ThreadRead> ThreadReads => Set<ThreadRead>();

    public DbSet<PushSubscription> PushSubscriptions => Set<PushSubscription>();

    public DbSet<ExpoPushRegistration> ExpoPushRegistrations => Set<ExpoPushRegistration>();

    public DbSet<UserAppearance> UserAppearances => Set<UserAppearance>();

    public DbSet<UserOutputStyle> UserOutputStyles => Set<UserOutputStyle>();

    public DbSet<BotPushMute> BotPushMutes => Set<BotPushMute>();

    public DbSet<Run> Runs => Set<Run>();

    public DbSet<RunEvent> RunEvents => Set<RunEvent>();

    public DbSet<ToolCall> ToolCalls => Set<ToolCall>();

    public DbSet<UsageRecord> UsageRecords => Set<UsageRecord>();

    public DbSet<AgentSession> AgentSessions => Set<AgentSession>();

    public DbSet<Sandbox> Sandboxes => Set<Sandbox>();

    public DbSet<Connector> Connectors => Set<Connector>();

    public DbSet<ConnectorJob> ConnectorJobs => Set<ConnectorJob>();

    public DbSet<ConnectorThreadApproval> ConnectorThreadApprovals => Set<ConnectorThreadApproval>();

    public DbSet<ConnectorBot> ConnectorBots => Set<ConnectorBot>();

    public DbSet<StoredFile> Files => Set<StoredFile>();

    public DbSet<FileByteReservation> FileByteReservations => Set<FileByteReservation>();

    public DbSet<PendingFileDeletion> PendingFileDeletions => Set<PendingFileDeletion>();

    public DbSet<PendingUploadDeletion> PendingUploadDeletions => Set<PendingUploadDeletion>();

    public DbSet<Secret> Secrets => Set<Secret>();

    public DbSet<MemoryNote> Memories => Set<MemoryNote>();

    public DbSet<MemoryForgetRequest> MemoryForgetRequests => Set<MemoryForgetRequest>();

    public DbSet<AuditLogEntry> AuditLog => Set<AuditLogEntry>();

    #endregion

    #region Model

    protected override void OnModelCreating(ModelBuilder builder)
    {
        base.OnModelCreating(builder);
        builder.ApplyConfigurationsFromAssembly(typeof(DroverDbContext).Assembly);
        builder.RenameIdentityTables();
    }

    #endregion
}
