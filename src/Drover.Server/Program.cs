var initializeDatabase = args is ["--initialize-database"];
if (args.Contains("--initialize-database") && !initializeDatabase)
{
    throw new InvalidOperationException("Database initialization must run as a standalone command.");
}

var resetPassword = args is [PasswordResetCommand.Argument, var resetEmail] ? resetEmail : null;
if (args.Contains(PasswordResetCommand.Argument) && resetPassword is null)
{
    throw new InvalidOperationException($"Usage: {PasswordResetCommand.Argument} person@example.com, as a standalone command.");
}

var builder = WebApplication.CreateBuilder(initializeDatabase || resetPassword is not null ? [] : args);
if (initializeDatabase)
{
    await DatabaseStartup.Initialize(builder.Configuration);
    return;
}

if (resetPassword is not null)
{
    Environment.ExitCode = await PasswordResetCommand.Run(builder.Configuration, resetPassword);
    return;
}

// The web host writes every request line to the log, query string included. A tool server's sign-in page sends the
// person's browser back with a one-time code in the query, so request lines are not logged. Failures still are.
builder.Logging.AddFilter("Microsoft.AspNetCore.Hosting.Diagnostics", LogLevel.Warning);

var policy = new DeploymentPolicySetup(builder.Configuration).Resolve();
var connectionString = string.Empty;
try
{
    connectionString = DatabaseStartup.ApplicationConnection(builder.Configuration, policy.Rules.AllowMigrationCredentialInServer);
}
catch (Exception exception) when (exception is InvalidOperationException or ArgumentException
    or IOException or UnauthorizedAccessException)
{
    using var loggerFactory = LoggerFactory.Create(logging => logging.AddConsole());
    var logger = loggerFactory.CreateLogger("Drover.Startup");
    logger.LogCritical("Database configuration is invalid. Configure a valid application database connection and its credentials.");
    Environment.ExitCode = 1;
    return;
}
var startupMigration = StartupMigration.ModeFor(builder.Configuration, policy.Rules.AllowMigrationCredentialInServer);
if (startupMigration is not StartupMigrationMode.Off && !await StartupMigration.Apply(builder.Configuration, startupMigration))
{
    Environment.ExitCode = 1;
    return;
}

var keyRingPath = builder.Configuration["DataProtection:KeyPath"]
    ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "drover", "keys");

var filesPath = builder.Configuration["Files:Path"]
    ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "drover", "files");

builder.Services.Configure<DatabaseOptions>(options => options.ConnectionString = connectionString);
builder.Services.AddHealthChecks().AddCheck<DatabaseHealthCheck>("database")
    .AddCheck<MigrationHealthCheck>("migrations");
builder.Services.AddOpenApi();
builder.Services.AddDroverData(connectionString);
builder.Services.AddDroverEngine();
builder.Services.Configure<RoutineDeliveryOptions>(builder.Configuration.GetSection("Drover:Routines"));
builder.Services.AddDroverPolicy(builder.Configuration);
builder.Services.AddDroverModels(builder.Configuration);
builder.Services.AddDroverDecisionModels();
builder.Services.AddDroverPhoneCallers();
builder.Services.AddDroverRunEngine(builder.Configuration);
builder.Services.AddDroverMemory(builder.Configuration, policy.Rules);
builder.Services.AddDroverSandboxes(builder.Configuration, policy.Rules);
builder.Services.AddDroverGit(builder.Configuration);
builder.Services.AddDroverWebTools(builder.Configuration);
builder.Services.AddDroverVoice(builder.Configuration);
builder.Services.AddDroverSecretVault(keyRingPath, builder.Configuration["DataProtection:CertificatePath"], builder.Configuration["DataProtection:CertificateKeyPath"]);
builder.Services.AddDroverSecurity(builder.Configuration);
builder.Services.AddRequestLimits();
builder.Services.AddSingleton(new KeyRingLocation(keyRingPath));
builder.Services.AddDroverPush(builder.Configuration, keyRingPath);
var fileStore = new LocalFileStore(filesPath);
builder.Services.AddSingleton<IFileStore>(fileStore);
builder.Services.AddSingleton<SetupCode>();
builder.Services.AddHostedService<SetupCodeAnnouncer>();
builder.Services.AddHostedService<MigrationStartupCheck>();

// Held mouse buttons are let go of in the host's stopping step, before any hosted service stops.
builder.Services.AddHostedService<SandboxHoldsRelease>();

var app = builder.Build();
_ = app.Services.GetRequiredService<AgentRuntimeCatalog>();
try
{
    fileStore.CheckWritable();
}
catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
{
    app.Logger.LogError("Files directory not writable: {Path}", Path.GetFullPath(filesPath));
}

app.UseTrustedProxies();
app.UseSecurityHeaders();
app.UseCookiePolicy();
var client = app.UseNativeClientFiles();
app.UseRouting();
app.UseWebSockets();
app.UseRequestLimits();
app.UseAuthentication();
app.UseAuthorization();
// After sign-in, so a limit can be a person's own. The sign-in limits are by address and are not affected.
app.UseRateLimiter();
app.UseMiddleware<SpaceMembershipMiddleware>();

var api = app.MapGroup("/api").AddEndpointFilter<AntiforgeryFilter>();
api.MapAccountEndpoints();
api.MapNativeSessionEndpoints(app);
api.MapRegistrationEndpoints();
api.MapPolicyEndpoints();
api.MapAgentRuntimeEndpoints();
api.MapModelProviderKindEndpoints();
api.MapTimeZones();
api.MapSpaceEndpoints();
api.MapPushEndpoints();
api.MapAppearanceEndpoints();
api.MapOutputStyleEndpoints();
api.MapToolSignInFinish();
api.MapFallback(() => Results.NotFound());
app.MapToolSignInCallback();
app.MapModelSignInReturn();
app.MapRoutineCalls();

// The API description is for building Drover; a running server does not hand it to strangers.
if (app.Environment.IsDevelopment())
{
    app.MapOpenApi();
}

app.MapHealthChecks("/health/live", new() { Predicate = _ => false });
app.MapHealthChecks("/health/ready");
app.MapNativeClientPages(client);

await app.RunAsync();

public partial class Program;
