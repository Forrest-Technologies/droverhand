namespace Drover.Engine.Tests.Connectors;

/// <summary>
/// A person's computer as the server sees it, in process: it keeps a claim open on one host's
/// <see cref="ConnectorBroker"/>, records every job it is handed, and answers each with what <see cref="Answer"/>
/// returns, after sending the output it is given.
/// </summary>
public sealed class ScriptedComputer : IAsyncDisposable
{
    #region Private Fields

    private readonly CancellationTokenSource stop = CancellationTokenSource.CreateLinkedTokenSource(RunWorld.Token);

    private readonly ConcurrentQueue<ConnectorJobAssignment> jobs = new();

    private readonly Task loop;

    #endregion

    #region Constructors

    public ScriptedComputer(EngineHost host, Guid spaceId, Guid userId, Connector connector)
    {
        var broker = host.Services.GetRequiredService<ConnectorBroker>();
        loop = Task.Run(() => Serve(broker, spaceId, userId, connector));
    }

    #endregion

    #region Properties

    public IReadOnlyList<ConnectorJobAssignment> Jobs => [.. jobs];

    /// <summary>The result a job gets, and whether it is an error. Defaults to a command that printed nothing.</summary>
    public Func<ConnectorJobAssignment, (JsonElement Result, bool IsError)> Answer { get; set; } =
        _ => (JsonSerializer.SerializeToElement(new LocalRunResult(0, false, "linux")), false);

    /// <summary>The picture a job's result carries beside it, as a screen job's does. None by default.</summary>
    public Func<ConnectorJobAssignment, byte[]?> Picture { get; set; } = _ => null;

    /// <summary>Output sent before the result, as stdout chunks.</summary>
    public IReadOnlyList<string> Output { get; set; } = [];

    #endregion

    #region Public Methods

    public async ValueTask DisposeAsync()
    {
        await stop.CancelAsync();

        // The loop ends by cancellation.
        await loop.ConfigureAwait(ConfigureAwaitOptions.SuppressThrowing);

        stop.Dispose();
    }

    #endregion

    #region Private Methods

    private async Task Serve(ConnectorBroker broker, Guid spaceId, Guid userId, Connector connector)
    {
        while (!stop.IsCancellationRequested)
        {
            var claimed = await broker.Claim(spaceId, userId, connector.Id, connector.CredentialStamp, stop.Token);

            if (claimed.Outcome is ClaimJobOutcome.Unauthorized)
            {
                return;
            }

            if (claimed.Job is not { } job)
            {
                continue;
            }

            jobs.Enqueue(job);

            foreach (var text in Output)
            {
                await broker.SubmitOutput(spaceId, userId, connector.Id, job.Id, new ConnectorJobOutputRequest(job.ClaimId, "stdout", text), stop.Token);
            }

            var (result, isError) = Answer(job);
            await broker.SubmitResult(spaceId, userId, connector.Id, job.Id, new ConnectorJobResultRequest(job.ClaimId, result, isError, Picture(job)), stop.Token);
        }
    }

    #endregion
}
