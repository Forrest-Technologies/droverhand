namespace Drover.Connector.Tests;

/// <summary>
/// What a request is told when the agent's input closes under it: the reason the agent was stopped, whichever of the
/// reader and the request sees the stop first.
/// </summary>
public sealed class AcpConnectionTests
{
    #region Public Methods

    [Fact]
    public async Task A_request_whose_write_fails_after_the_agent_was_stopped_says_why_it_was_stopped()
    {
        AcpConnection? connection = null;
        var input = new ClosingStream(() => connection!.Stop(AcpConnection.InvalidSentence));
        var output = new SilentStream();
        await using var made = connection = new AcpConnection(new AgentChannel(input, output, output.End), NullLogger.Instance);

        var request = async () => await connection.Request("session/prompt", new { }, TestContext.Current.CancellationToken);

        (await request.Should().ThrowAsync<AcpFailedException>()).WithMessage(AcpConnection.InvalidSentence);
    }

    [Fact]
    public async Task A_request_whose_write_fails_on_its_own_says_the_agent_stopped_and_nothing_of_the_exception()
    {
        var output = new SilentStream();
        await using var connection = new AcpConnection(new AgentChannel(new ClosingStream(() => { }), output, output.End), NullLogger.Instance);

        var request = async () => await connection.Request("session/prompt", new { }, TestContext.Current.CancellationToken);

        (await request.Should().ThrowAsync<AcpFailedException>()).WithMessage(AcpConnection.GoneSentence);
    }

    #endregion

    #region Streams

    /// <summary>The agent's input, closed: the first write runs <paramref name="closing"/> and then fails as a closed stream does.</summary>
    private sealed class ClosingStream(Action closing) : MemoryStream
    {
        public override ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            closing();
            throw new ObjectDisposedException(nameof(ClosingStream));
        }
    }

    /// <summary>The agent's output, which says nothing and ends when the agent is stopped.</summary>
    private sealed class SilentStream : MemoryStream
    {
        #region Private Fields

        private readonly TaskCompletionSource ended = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Public Methods

        public void End() => ended.TrySetResult();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await ended.Task.WaitAsync(cancellationToken);
            return 0;
        }

        #endregion
    }

    #endregion
}
