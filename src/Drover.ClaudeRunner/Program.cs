if (args is [StubToolServer.Command, var toolsFile])
{
    Environment.ExitCode = await StubToolServer.Serve(toolsFile);
    return;
}

var builder = WebApplication.CreateBuilder(args);
builder.Logging.AddFilter("Microsoft.AspNetCore.Hosting.Diagnostics", LogLevel.Warning);
builder.Services.Configure<RunnerOptions>(builder.Configuration.GetSection(RunnerOptions.Section));
builder.Services.AddSingleton<Profiles>();
builder.Services.AddSingleton<ClaudeCli>();
builder.Services.AddSingleton<SignIns>();
builder.Services.AddSingleton<Turns>();

var app = builder.Build();
var secret = app.Services.GetRequiredService<IOptions<RunnerOptions>>().Value.ReadSecret();

if (secret is null || secret.Length < RunnerOptions.ShortestSecret)
{
    app.Logger.LogCritical("The runner needs a shared secret of at least {Length} characters in ClaudeRunner:Secret or ClaudeRunner:SecretFile", RunnerOptions.ShortestSecret);
    Environment.ExitCode = 1;
    return;
}

app.Use(RunnerEndpoints.RequireSecret(secret));
app.MapRunnerEndpoints();
await app.RunAsync();


/// <summary>The program's entry point, named so the tests can start it.</summary>
public partial class Program;
