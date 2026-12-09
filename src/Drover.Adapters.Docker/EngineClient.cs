namespace Drover.Adapters.Docker;

/// <summary>
/// The Docker Engine calls the adapter makes, one method each, and no others. Each failure becomes a
/// <see cref="SandboxProviderException"/> with fixed words; the engine's own message is read only to tell a stopped
/// container from a changing one.
/// </summary>
internal sealed class EngineClient(IHttpClientFactory httpClients, string clientName, ILogger logger)
{
    #region Private Fields

    private static readonly JsonSerializerOptions json = new(JsonSerializerDefaults.Web)
    {
        PropertyNamingPolicy = null,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    #endregion

    #region Constants

    private static readonly TimeSpan callLimit = TimeSpan.FromMinutes(2);

    private const long MaxAnswerBytes = 4 * 1024 * 1024;

    #endregion

    #region Public Methods

    /// <summary>Asks the engine, through whatever stands in front of it, whether it is there. Fails with the words to act on.</summary>
    public async Task Ping(CancellationToken cancellationToken) =>
        (await Send(HttpMethod.Get, "/_ping", null, cancellationToken)).EnsureSuccess();

    /// <summary>The id of the image a name stands for now, or null when the host has no such image.</summary>
    public async Task<string?> ImageId(string image, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/images/{Escape(image)}/json", null, cancellationToken);

        return answer.Status == 404 ? null : answer.Read<ImageReply>().Id;
    }

    /// <summary>Whether the image is on the host. Anything but a clear yes or no is a failure.</summary>
    public async Task<bool> HasImage(string image, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/images/{Escape(image)}/json", null, cancellationToken);

        return answer.Status switch
        {
            404 => false,
            _ when answer.IsSuccess => true,
            _ => throw answer.Failure(),
        };
    }

    public async Task<ContainerReply?> InspectContainer(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/containers/{Escape(name)}/json", null, cancellationToken);

        return answer.Status == 404 ? null : answer.Read<ContainerReply>();
    }

    /// <summary>
    /// The container with this name, or whose id starts with this, read from the container list. The list carries no
    /// container's settings, so the engine proxy allows it where it refuses to describe any container but a sandbox.
    /// </summary>
    public async Task<ContainerSummary?> FindContainer(string nameOrId, CancellationToken cancellationToken)
    {
        foreach (var (kind, value) in new[] { ("id", nameOrId), ("name", $"^/{Regex.Escape(nameOrId)}$") })
        {
            var filters = JsonSerializer.Serialize(new Dictionary<string, string[]> { [kind] = [value] });
            var answer = await Send(HttpMethod.Get, $"/containers/json?filters={Uri.EscapeDataString(filters)}", null, cancellationToken);
            var found = answer.Read<List<ContainerSummary>>();

            if (found.Count == 1)
            {
                return found[0];
            }
        }

        return null;
    }

    /// <summary>The containers, running or not, whose <c>drover.key</c> label is this.</summary>
    public async Task<IReadOnlyList<ContainerSummary>> ListByKey(Guid key, CancellationToken cancellationToken)
    {
        var filters = JsonSerializer.Serialize(new Dictionary<string, string[]> { ["label"] = [$"{SandboxLabels.Key}={key:D}"] });
        var answer = await Send(
            HttpMethod.Get,
            $"/containers/json?all=true&filters={Uri.EscapeDataString(filters)}",
            null,
            cancellationToken);

        return answer.Read<List<ContainerSummary>>();
    }

    /// <summary>Makes the container. A 409 (the name is taken) returns null; a 404 means the image is not on the host.</summary>
    public async Task<string?> CreateContainer(string name, CreateContainerRequest request, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Post, $"/containers/create?name={Uri.EscapeDataString(name)}", request, cancellationToken);

        return answer.Status switch
        {
            404 => throw DockerFailures.NoImage(),
            409 => null,
            _ => answer.Read<CreateContainerReply>().Id,
        };
    }

    /// <summary>Starts the container. One already running (304) is as good.</summary>
    public async Task StartContainer(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Post, $"/containers/{Escape(name)}/start", null, cancellationToken);

        if (answer.Status != 304)
        {
            answer.EnsureSuccess();
        }
    }

    /// <summary>Stops the container, killing what is left after <paramref name="grace"/>. One already stopped (304) is as good.</summary>
    public async Task StopContainer(string name, TimeSpan grace, CancellationToken cancellationToken)
    {
        var seconds = (int)Math.Ceiling(grace.TotalSeconds);
        var answer = await Send(HttpMethod.Post, $"/containers/{Escape(name)}/stop?t={seconds}", null, cancellationToken);

        if (answer.Status != 304)
        {
            answer.EnsureSuccess();
        }
    }

    /// <summary>Removes the container with force, keeping its volume. One already gone is as good.</summary>
    public async Task RemoveContainer(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Delete, $"/containers/{Escape(name)}?force=true", null, cancellationToken);

        if (answer.Status != 404)
        {
            answer.EnsureSuccess();
        }
    }

    /// <summary>Makes the volume, or returns the one of that name, which keeps its files.</summary>
    public async Task CreateVolume(CreateVolumeRequest request, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Post, "/volumes/create", request, cancellationToken);
        answer.EnsureSuccess();
    }

    public async Task<VolumeReply?> InspectVolume(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/volumes/{Escape(name)}", null, cancellationToken);

        return answer.Status == 404 ? null : answer.Read<VolumeReply>();
    }

    /// <summary>Removes the volume. One already gone is as good.</summary>
    public async Task RemoveVolume(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Delete, $"/volumes/{Escape(name)}", null, cancellationToken);

        if (answer.Status != 404)
        {
            answer.EnsureSuccess();
        }
    }

    /// <summary>Renames the container, which keeps its volume and its place on any network.</summary>
    public async Task RenameContainer(string name, string newName, CancellationToken cancellationToken) =>
        (await Send(HttpMethod.Post, $"/containers/{Escape(name)}/rename?name={Uri.EscapeDataString(newName)}", null, cancellationToken)).EnsureSuccess();

    public async Task<NetworkReply?> InspectNetwork(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/networks/{Escape(name)}", null, cancellationToken);

        return answer.Status == 404 ? null : answer.Read<NetworkReply>();
    }

    /// <summary>The networks the adapter made, by their label.</summary>
    public async Task<IReadOnlyList<NetworkReply>> ListManagedNetworks(CancellationToken cancellationToken)
    {
        var filters = JsonSerializer.Serialize(new Dictionary<string, string[]> { ["label"] = [$"{SandboxLabels.Managed}=true"] });
        var answer = await Send(HttpMethod.Get, $"/networks?filters={Uri.EscapeDataString(filters)}", null, cancellationToken);

        return answer.Read<List<NetworkReply>>();
    }

    /// <summary>Makes the network. A 409 (the name is taken) returns false.</summary>
    public async Task<bool> CreateNetwork(CreateNetworkRequest request, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Post, "/networks/create", request, cancellationToken);

        if (answer.Status == 409)
        {
            return false;
        }

        answer.EnsureSuccess();

        return true;
    }

    public async Task ConnectNetwork(string network, ConnectNetworkRequest request, CancellationToken cancellationToken) =>
        (await Send(HttpMethod.Post, $"/networks/{Escape(network)}/connect", request, cancellationToken)).EnsureSuccess();

    /// <summary>Disconnects a container, forced. One that is not connected, or a network that is gone, is as good.</summary>
    public async Task DisconnectNetwork(string network, string container, CancellationToken cancellationToken)
    {
        var answer = await Send(
            HttpMethod.Post,
            $"/networks/{Escape(network)}/disconnect",
            new DisconnectNetworkRequest(container, Force: true),
            cancellationToken);

        if (answer.Status is not (404 or 400 or 403))
        {
            answer.EnsureSuccess();
        }
    }

    /// <summary>Removes the network. One already gone is as good.</summary>
    public async Task RemoveNetwork(string name, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Delete, $"/networks/{Escape(name)}", null, cancellationToken);

        if (answer.Status != 404)
        {
            answer.EnsureSuccess();
        }
    }

    public async Task<string> CreateExec(string container, ExecCreateRequest request, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Post, $"/containers/{Escape(container)}/exec", request, cancellationToken);

        return answer.Read<ExecCreateReply>().Id;
    }

    public async Task<ExecReply> InspectExec(string execId, CancellationToken cancellationToken)
    {
        var answer = await Send(HttpMethod.Get, $"/exec/{Escape(execId)}/json", null, cancellationToken);

        return answer.Read<ExecReply>();
    }

    public static byte[] Serialize<T>(T value) => JsonSerializer.SerializeToUtf8Bytes(value, json);

    #endregion

    #region Private Methods

    private async Task<EngineAnswer> Send(HttpMethod method, string path, object? body, CancellationToken cancellationToken)
    {
        using var request = new HttpRequestMessage(method, new Uri(path, UriKind.Relative));

        if (body is not null)
        {
            request.Content = new ByteArrayContent(JsonSerializer.SerializeToUtf8Bytes(body, body.GetType(), json));
            request.Content.Headers.ContentType = new("application/json");
        }

        using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        limit.CancelAfter(callLimit);

        try
        {
            using var response = await httpClients.CreateClient(clientName)
                .SendAsync(request, HttpCompletionOption.ResponseContentRead, limit.Token);
            var bytes = await response.Content.ReadAsByteArrayAsync(limit.Token);

            return new EngineAnswer((int)response.StatusCode, bytes.Length > MaxAnswerBytes ? [] : bytes);
        }
        catch (HttpRequestException failure)
        {
            logger.LogWarning("Docker could not be reached: {Failure}", failure.GetType().Name);
            throw DockerFailures.Unreachable();
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw new SandboxProviderException(SandboxFailure.Unavailable, "Docker did not answer in time. Try again shortly.");
        }
    }

    /// <summary>A path segment: the colon and slash of an image name are fine in a path, the rest is escaped.</summary>
    private static string Escape(string segment) => Uri.EscapeDataString(segment).Replace("%3A", ":", StringComparison.Ordinal);

    #endregion

    #region Nested Types

    /// <summary>One answer: its status and body, read the way the calling method needs.</summary>
    private readonly record struct EngineAnswer(int Status, byte[] Body)
    {
        public bool IsSuccess => Status is >= 200 and < 300;

        public SandboxProviderException Failure() => DockerFailures.FromStatus(Status, Message());

        public void EnsureSuccess()
        {
            if (!IsSuccess)
            {
                throw Failure();
            }
        }

        public T Read<T>()
        {
            EnsureSuccess();

            try
            {
                return JsonSerializer.Deserialize<T>(Body, json) ?? throw DockerFailures.Malformed();
            }
            catch (JsonException)
            {
                throw DockerFailures.Malformed();
            }
        }

        private string? Message()
        {
            try
            {
                return Body.Length == 0 ? null : JsonSerializer.Deserialize<EngineMessage>(Body, json)?.Message;
            }
#pragma warning disable DRV0005
            catch (JsonException)
            {
                return null;
            }
#pragma warning restore DRV0005
        }
    }

    #endregion
}
