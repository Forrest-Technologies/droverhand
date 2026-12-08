namespace Drover.Adapters.Tests.Support;

/// <summary>
/// Records what the Docker adapter says to a real engine, to write it out as a fixture. It sits in the client's
/// pipeline (<see cref="Tap"/>) and around the exec connector (<see cref="Wrap"/>). Only the live conformance run uses
/// it, and only when DROVER_TEST_DOCKER_CAPTURE names a folder: the files it writes are then reviewed and committed as
/// captured fixtures. Identifiers are scrubbed on the way out, so a replay never depends on the capturing machine.
/// </summary>
internal sealed partial class DockerCapture
{
    #region Private Fields

    private readonly List<Exchange> exchanges = [];

    private readonly List<StreamRecord> streams = [];

    private readonly Lock gate = new();

    private bool paused;

    #endregion

    #region Public Methods

    /// <summary>Stops recording, for cleanup and for the version question, which a replay never asks.</summary>
    public IDisposable Pause()
    {
        lock (gate)
        {
            paused = true;
        }

        return new Resume(this);
    }

    public DelegatingHandler Tap() => new TapHandler(this);

    public IExecConnector Wrap(IExecConnector real) => new TapConnector(this, real);

    /// <summary>Writes the fixture, with ids made up and the capturing machine's token hash swapped for the rig's.</summary>
    public void Write(string folder, string scenario, string engineDescription)
    {
        Exchange[] kept;
        StreamRecord[] opened;

        lock (gate)
        {
            kept = [.. exchanges];
            opened = [.. streams];
        }

        var tokenHash = kept
            .Select(exchange => TokenLabel().Match(exchange.RequestBody))
            .FirstOrDefault(match => match.Success)?.Groups[1].Value;
        var map = new Dictionary<string, string>(StringComparer.Ordinal);

        if (tokenHash is not null)
        {
            map[tokenHash] = DockerRig.TokenHashPlaceholder;
        }

        var text = string.Concat(
            kept.Select(exchange => $"{exchange.Path}{Encoding.UTF8.GetString(exchange.Body)}")
                .Concat(opened.Select(stream => stream.Path)));

        foreach (Match match in LongId().Matches(text))
        {
            if (!map.ContainsKey(match.Value))
            {
                var fake = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes($"drover-fixture-id-{map.Count}")));
                map[match.Value] = fake;
            }
        }

        string Scrub(string value)
        {
            foreach (var (real, fake) in map)
            {
                value = value.Replace(real, fake, StringComparison.Ordinal).Replace(real[..12], fake[..12], StringComparison.Ordinal);
            }

            return value;
        }

        using var buffer = new MemoryStream();

        using (var writer = new Utf8JsonWriter(buffer, new JsonWriterOptions { Indented = true }))
        {
            writer.WriteStartObject();
            writer.WriteString("provenance", kept.Length == 0 ? "hand-written" : "captured");
            writer.WriteString(
                "note",
                kept.Length == 0
                ? "hand-written: this scenario asks nothing of the engine, so there is nothing to capture."
                : string.Join(
                    ' ',
                    $"Captured from {engineDescription} on {DateTime.UtcNow:yyyy-MM-dd} by running the {scenario} scenario of the",
                    "live conformance suite against a local engine with DROVER_TEST_DOCKER_CAPTURE set. Scrubbed: container,",
                    "exec and image ids are replaced by made-up ones (the same id keeps the same replacement, and the short",
                    "form follows it), and the access token's hash label by a placeholder (0...01) that the replay swaps for the hash of the rig's token. Everything else,",
                    "including times and the order of answers, is as returned."));
            writer.WriteStartArray("exchanges");

            foreach (var exchange in kept)
            {
                WriteExchange(writer, exchange, Scrub);
            }

            writer.WriteEndArray();
            writer.WriteStartArray("streams");

            foreach (var stream in opened)
            {
                writer.WriteStartObject();
                writer.WriteString("path", Scrub(stream.Path));
                writer.WriteString("output_base64", Convert.ToBase64String(stream.Output.ToArray()));

                if (stream.Input.Length > 0)
                {
                    writer.WriteString("input_base64", Convert.ToBase64String(stream.Input.ToArray()));
                }

                if (stream.HoldsOpen)
                {
                    writer.WriteBoolean("holds_open", true);
                }

                writer.WriteEndObject();
            }

            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        Directory.CreateDirectory(folder);
        File.WriteAllText(Path.Combine(folder, $"{scenario}.json"), $"{Encoding.UTF8.GetString(buffer.ToArray())}\n");
    }

    #endregion

    #region Private Methods

    private static void WriteExchange(Utf8JsonWriter writer, Exchange exchange, Func<string, string> scrub)
    {
        writer.WriteStartObject();
        writer.WriteString("method", exchange.Method);
        writer.WriteString("path", scrub(exchange.Path));
        writer.WriteNumber("status", exchange.Status);

        if (exchange.Body.Length > 0)
        {
            var text = scrub(Encoding.UTF8.GetString(exchange.Body));

            try
            {
                using var json = JsonDocument.Parse(text);
                writer.WritePropertyName("body");
                json.RootElement.WriteTo(writer);
            }
#pragma warning disable DRV0005
            catch (JsonException)
            {
                // Not JSON (a plain text reply): kept as bytes.
                writer.WriteString("bytes_base64", Convert.ToBase64String(Encoding.UTF8.GetBytes(text)));
            }
#pragma warning restore DRV0005
        }

        writer.WriteEndObject();
    }

    private void Add(Exchange exchange)
    {
        lock (gate)
        {
            if (!paused)
            {
                exchanges.Add(exchange);
            }
        }
    }

    [GeneratedRegex("[0-9a-f]{64}")]
    private static partial Regex LongId();

    [GeneratedRegex("\"drover\\.token\":\"([0-9a-f]{64})\"")]
    private static partial Regex TokenLabel();

    #endregion

    #region Records

    private sealed record Exchange(string Method, string Path, string RequestBody, int Status, byte[] Body);

    private sealed class StreamRecord(string path)
    {
        #region Properties

        public string Path { get; } = path;

        public MemoryStream Output { get; } = new();

        public MemoryStream Input { get; } = new();

        public bool HoldsOpen { get; set; }

        public bool Ended { get; set; }

        #endregion
    }

    private sealed class Resume(DockerCapture capture) : IDisposable
    {
        public void Dispose()
        {
            lock (capture.gate)
            {
                capture.paused = false;
            }
        }
    }

    #endregion

    #region Taps

    private sealed class TapHandler(DockerCapture capture) : DelegatingHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var requestBody = request.Content is null ? string.Empty : await request.Content.ReadAsStringAsync(cancellationToken);
            var response = await base.SendAsync(request, cancellationToken);

            await response.Content.LoadIntoBufferAsync(cancellationToken);
            capture.Add(new Exchange(
                request.Method.Method,
                request.RequestUri!.AbsolutePath,
                requestBody,
                (int)response.StatusCode,
                await response.Content.ReadAsByteArrayAsync(cancellationToken)));

            return response;
        }
    }

    private sealed class TapConnector(DockerCapture capture, IExecConnector real) : IExecConnector
    {
        public async Task<ExecConnection> Open(string path, ReadOnlyMemory<byte> body, CancellationToken cancellationToken)
        {
            var connection = await real.Open(path, body, cancellationToken);
            var recorded = new StreamRecord(path);

            lock (capture.gate)
            {
                if (capture.paused)
                {
                    return connection;
                }

                foreach (var earlier in capture.streams.Where(stream => !stream.Ended))
                {
                    earlier.HoldsOpen = true;
                }

                capture.streams.Add(recorded);
            }

            return new ExecConnection(new Tee(connection.Stream, recorded), connection.CompleteWriting);
        }
    }

    private sealed class Tee(Stream inner, StreamRecord recorded) : Stream
    {
        #region Properties

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => true;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        #endregion

        #region Overrides

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            var count = await inner.ReadAsync(buffer, cancellationToken);

            if (count == 0)
            {
                recorded.Ended = true;
            }
            else
            {
                recorded.Output.Write(buffer.Span[..count]);
            }

            return count;
        }

        public override async ValueTask WriteAsync(ReadOnlyMemory<byte> buffer, CancellationToken cancellationToken = default)
        {
            recorded.Input.Write(buffer.Span);
            await inner.WriteAsync(buffer, cancellationToken);
        }

        public override Task WriteAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            WriteAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
            ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override void Flush() => inner.Flush();

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override async ValueTask DisposeAsync()
        {
            await inner.DisposeAsync();
            await base.DisposeAsync();
        }

        #endregion
    }

    #endregion
}
