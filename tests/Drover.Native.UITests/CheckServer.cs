namespace Drover.Native.UITests;

/// <summary>
/// The real server, in process, listening on a loopback port over HTTPS with a certificate made for this run, over
/// a database of its own. A scripted model answers every message with <see cref="Reply"/>, so a conversation runs
/// through the real engine with no network. Given a sandbox provider, which records what it is asked to do, bots can
/// have a desktop sandbox too, as the Android proof needs.
/// </summary>
internal sealed class CheckServer(
    TestDatabase database,
    X509Certificate2 certificate,
    string folder,
    MemorySandboxProvider? sandbox = null)
    : WebApplicationFactory<global::Program>
{
    #region Private Fields

    public const string Reply = "Hello from the check bot.";

    // The screen checks send a message and get its reply, then one that is offered as a rule and get its reply.
    // The next turn says it started and then holds its run until the run is stopped, so the composer shows Stop for
    // as long as that check needs to look at it. The check stops it only once those words are shown, so the held
    // turn is always taken by the run it was meant for. The card step then asks for cards: one turn of tool calls and the reply after it. The rest
    // are spare, in case the engine asks the model for anything else. The Android proof sends more messages and holds
    // none.
    private static readonly IReadOnlyList<ModelOutput>[] cardTurns = [CheckCards.Turn(), [new TextOutput(Reply)]];

    private readonly LogTail log = new();

    private readonly ScriptedModel script = new(
    [
        [new TextOutput(Reply)],
        [new TextOutput(Reply)],
        sandbox is null ? [new TextOutput(Checks.HeldRun.Started), new PauseOutput()] : [new TextOutput(Reply)],
        .. sandbox is null ? cardTurns : [],
        .. Enumerable.Repeat<IReadOnlyList<ModelOutput>>([new TextOutput(Reply)], 8),
    ]);

    #endregion

    #region Properties

    /// <summary>The address the app connects to.</summary>
    public Uri Origin => new(Services.GetRequiredService<IServer>().Features.GetRequiredFeature<IServerAddressesFeature>().Addresses
        .Select(address => new Uri(address))
        .Select(address => $"https://127.0.0.1:{address.Port}/")
        .First());

    public string SetupCode => Services.GetRequiredService<SetupCode>().Display;

    #endregion

    #region Public Methods

    /// <summary>The end of what the server logged, oldest first, for a check that failed.</summary>
    public string RecentLog() => log.Text();

    /// <summary>
    /// What the server was doing when a check failed: how many times the scripted model was called and what the
    /// last call was given, and what each database connection of the check was running and waiting for.
    /// </summary>
    public async Task<string> Diagnosis()
    {
        var text = new StringBuilder().AppendLine();
        var seen = script.Requests;
        text.AppendLine($"The scripted model was called {seen.Count} times.");

        foreach (var (request, number) in seen.TakeLast(3).Select((request, index) => (request, seen.Count - Math.Min(3, seen.Count) + index)))
        {
            text.AppendLine($"Call {number}: {string.Join(" / ", request.TakeLast(3).Select(message => $"{message.Role}: {message.Summary}"))}");
        }

        try
        {
            await using var connection = new NpgsqlConnection(database.AppConnectionString);
            await connection.OpenAsync();
            await using var command = new NpgsqlCommand(
                "SELECT pid, state, wait_event_type, wait_event, now() - state_change, left(query, 140) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()",
                connection);
            await using var reader = await command.ExecuteReaderAsync();
            while (await reader.ReadAsync())
            {
                text.AppendLine($"Connection {reader[0]} {reader[1]} waiting on {reader[2]}/{reader[3]} for {reader[4]}: {reader[5]}");
            }
        }
        catch (Exception exception) when (exception is NpgsqlException or InvalidOperationException)
        {
            return $"{text}The connections could not be read: {exception.Message}";
        }

        return text.ToString();
    }

    /// <summary>Starts listening on a free loopback port.</summary>
    public void Start()
    {
        UseKestrel(kestrel => kestrel.Listen(IPAddress.Loopback, 0, listen => listen.UseHttps(certificate)));
        StartServer();
    }

    /// <summary>
    /// Asks the server's readiness endpoint over the same HTTPS connection the app will use, again and again with a
    /// growing wait, until it answers that the server and its database are ready. The wait is bounded by
    /// <paramref name="limit"/>. When it runs out the exception carries the last answer and the end of the server's
    /// log, so a server that never came up is reported with what it said. A server that is ready answers the first
    /// ask, so the wait costs one request.
    /// </summary>
    public async Task WaitUntilReady(TimeSpan limit, ILogger logger)
    {
        var hash = TestCertificate.Hash(certificate);
        using var handler = new HttpClientHandler
        {
            ServerCertificateCustomValidationCallback = (_, presented, _, _) =>
                string.Equals(presented?.GetCertHashString(HashAlgorithmName.SHA256), hash, StringComparison.OrdinalIgnoreCase),
        };
        using var http = new HttpClient(handler) { BaseAddress = Origin, Timeout = TimeSpan.FromSeconds(5) };
        var watch = Stopwatch.StartNew();
        var delay = TimeSpan.FromMilliseconds(100);

        for (var attempt = 1; ; attempt++)
        {
            string answer;
            try
            {
                using var response = await http.GetAsync(new Uri("/health/ready", UriKind.Relative));
                if (response.IsSuccessStatusCode)
                {
                    logger.LogInformation(
                        "The test server was ready after {Milliseconds} ms and {Attempts} attempt(s)", watch.ElapsedMilliseconds, attempt);
                    return;
                }

                answer = $"HTTP {(int)response.StatusCode}";
            }
            catch (Exception exception) when (exception is HttpRequestException or TaskCanceledException)
            {
                logger.LogDebug(exception, "The readiness request to the test server failed");
                answer = $"{exception.GetType().Name}: {exception.Message}";
            }

            if (watch.Elapsed + delay > limit)
            {
                throw new InvalidOperationException(
                    $"The test server at {Origin} was not ready after {watch.Elapsed.TotalSeconds:0} s and {attempt} attempts. The last answer was {answer}. The end of its log:{Environment.NewLine}{log.Text()}");
            }

            logger.LogWarning(
                "The test server was not ready (attempt {Attempt}: {Answer}); asking again in {DelayMilliseconds} ms",
                attempt, answer, delay.TotalMilliseconds);
            await Task.Delay(delay);
            delay = TimeSpan.FromMilliseconds(Math.Min(delay.TotalMilliseconds * 2, 2000));
        }
    }

    #endregion

    #region Overrides

    protected override void ConfigureWebHost(IWebHostBuilder builder)
    {
        // The app talks only to the API, so the server's own files are the ones built beside the harness.
        builder.UseContentRoot(AppContext.BaseDirectory);
        builder.UseSetting("ConnectionStrings:Drover", database.AppConnectionString);
        builder.UseSetting("DataProtection:KeyPath", Path.Combine(folder, "keys"));
        builder.UseSetting("Files:Path", Path.Combine(folder, "files"));
        // A tool sign-in connection needs a public address to save; the checks never start one.
        builder.UseSetting("Drover:PublicUrl", "https://127.0.0.1:1/");
        builder.UseSetting("Drover:SignInRateLimit:PermitLimit", "1000");
        foreach (var (rule, value) in CheckCards.Ceilings)
        {
            builder.UseSetting($"Drover:Policy:Rules:{rule}", value);
        }

        builder.ConfigureLogging(logging =>
        {
            // The console still shows only warnings. The tail keeps what the server's own code says at information
            // too, such as a cancel request and how the run ended, so a failed check can be traced from the log.
            logging.SetMinimumLevel(LogLevel.Information);
            logging.AddFilter("Microsoft", LogLevel.Warning);
            logging.AddFilter("System", LogLevel.Warning);
            logging.AddFilter("Drover.Agents", LogLevel.Trace);
            logging.AddFilter("Drover.Engine.Runs", LogLevel.Trace);
            logging.AddFilter<Microsoft.Extensions.Logging.Console.ConsoleLoggerProvider>(null, LogLevel.Warning);
            logging.AddProvider(log);
        });
        builder.ConfigureServices(services =>
        {
            services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(script));
            services.AddSingleton<Drover.Engine.Rules.FindDecisionModel>(_ => (_, _, _) =>
                Task.FromResult<Drover.Engine.Rules.SpaceDecisionModel?>(new(new CheckDecisionModel(), "check-judge", null)));

            if (sandbox is not null)
            {
                services.AddSingleton<ISandboxProvider>(sandbox);
                services.AddSandboxTools();
            }
        });
    }

    #endregion
}

/// <summary>Answers the three questions that read a sentence, so the editor can offer that field during the checks.</summary>
internal sealed class CheckDecisionModel : Drover.Domain.Decisions.IDecisionModel
{
    #region Private Fields

    // Only a chat message that contains this is offered back as a rule. The editor reads a sentence, not a message.
    private const string Marker = "Always ask me before sending an email.";

    #endregion

    #region Public Methods

    public Task<Drover.Domain.Decisions.DecisionAnswer> Decide(Drover.Domain.Decisions.DecisionRequest request, CancellationToken cancellationToken)
    {
        var offer = request.State.TryGetValue("message", out var message)
            && message.Contains(Marker, StringComparison.Ordinal);
        var answers = new Dictionary<string, Drover.Domain.Decisions.DecisionResult>(StringComparer.Ordinal);

        foreach (var question in request.Questions)
        {
            if (question.Choices.Count == 0)
            {
                var yes = !offer ? 0.9 : question.Name == "covered" ? 0.1 : 0.95;
                answers[question.Name] = new() { Yes = yes };
                continue;
            }

            var choices = new Dictionary<string, double>(StringComparer.Ordinal);

            for (var index = 0; index < question.Choices.Count; index++)
            {
                choices[question.Choices[index]] = index == 0 ? 0.9 : 0.05;
            }

            answers[question.Name] = new() { Choices = choices };
        }

        return Task.FromResult(new Drover.Domain.Decisions.DecisionAnswer(answers, 1));
    }

    #endregion
}
