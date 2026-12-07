namespace Drover.Adapters.OpenAICompatible;

/// <summary>Haru's duplex protocol, reached only through the operator's configured voice service.</summary>
internal sealed class HaruVoice(IHttpClientFactory clients) : IRealtimeVoice
{
    #region Private Fields

    private static readonly TimeSpan openTimeout = TimeSpan.FromSeconds(20);

    #endregion

    #region Properties

    public string Kind => ModelConnectionKinds.ServerHaru;

    #endregion

    #region Interface Implementations

    public IReadOnlyList<VoiceOption> ListVoices(string model) => [new("default", "Default")];

    public async Task<IRealtimeVoiceSession> Open(
        ModelEndpoint connection,
        string? apiKey,
        RealtimeVoiceOptions options,
        CancellationToken cancellationToken)
    {
        var address = VoiceSocket.Address(connection.BaseAddress, "realtime");
        address.Query = "duplex=1";

        using var opening = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        opening.CancelAfter(openTimeout);
        using var client = clients.CreateClient(OperatorSpeech.HttpClientName);
        VoiceSocket? socket = null;

        try
        {
            socket = await VoiceSocket.Connect(client, address.Uri, apiKey, opening.Token);
            var session = new HaruVoiceSession(socket);
            await session.Configure(options, opening.Token);
            socket = null;
            return session;
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw ModelProviderException.FromNetwork();
        }
        finally
        {
            socket?.Dispose();
        }
    }

    #endregion
}
