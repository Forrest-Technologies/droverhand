namespace Drover.Adapters.Honcho;

public sealed class HonchoMemoryProvider(
    IHttpClientFactory clients,
    IOptions<HonchoOptions> options) : IMemoryProvider, IDisposable
{
    #region Private Fields

    private readonly MemoryCache provisioned = new(new MemoryCacheOptions { SizeLimit = 2048 });

    #endregion

    #region Constants

    public const string ProviderKind = "honcho";

    internal const string HttpClientName = "HonchoMemory";

    private const int MessageCharacters = 25_000;

    // The API echoes the batch. Bound its JSON size even when every character must be escaped.
    private const int MessagesPerBatch = 4;

    private const int MaxSourceThreads = 1000;

    #endregion

    #region Properties

    public string Kind => ProviderKind;

    public int RecallSourceLimit => MaxSourceThreads;

    #endregion

    #region Interface Implementations

    public async Task Remember(MemoryScope scope, IReadOnlyList<MemoryTurn> turns, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (turns.Count == 0)
        {
            return;
        }

        using var client = clients.CreateClient(HttpClientName);
        var workspace = WorkspacePath(scope.SpaceId, scope.PersonId);
        var session = $"{workspace}/sessions/{scope.ThreadId:N}";
        await EnsureSession(client, workspace, scope, cancellationToken);

        try
        {
            foreach (var batch in Messages(scope, turns).Chunk(MessagesPerBatch))
            {
                using var response = await Send(client, HttpMethod.Post, $"{session}/messages",
                    new { messages = batch }, cancellationToken);
            }
        }
        catch (MemoryProviderException)
        {
            provisioned.Remove((workspace, scope.ThreadId));
            throw;
        }
    }

    public async Task<MemoryRecall?> Recall(
        MemoryScope scope,
        MemoryRecallRequest request,
        CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();

        if (request.MaxCharacters <= 0)
        {
            return null;
        }

        using var client = clients.CreateClient(HttpClientName);
        var workspace = WorkspacePath(scope.SpaceId, scope.PersonId);
        var bot = scope.BotId.ToString("N");
        var sessions = request.SourceThreadIds
            ?? await ReadActiveThread(client, workspace, scope.ThreadId, cancellationToken);
        if (sessions.Count == 0)
        {
            return null;
        }

        var search = string.IsNullOrWhiteSpace(request.LatestMessage)
            ? null
            : Truncate(request.LatestMessage, MessageCharacters);
        var limit = Math.Clamp(request.MaxCharacters / 120, 1, 25);
        var searchQuery = limit > 1 ? search : null;
        var semanticLimit = searchQuery is null ? (int?)null : Math.Max(1, limit / 3);
        var includeMostFrequent = limit >= (searchQuery is null ? 2 : 3);
        // Source IDs from Drover exclude deleted threads even if Honcho has not processed their deletion yet.
        using var response = await Send(client, HttpMethod.Post, $"{workspace}/peers/{bot}/representation",
            new
            {
                target = scope.PersonId.ToString("N"),
                filters = new { session_id = sessions.Take(RecallSourceLimit).Select(id => id.ToString("N")) },
                search_query = searchQuery,
                search_top_k = semanticLimit,
                include_most_frequent = includeMostFrequent,
                max_conclusions = limit,
            }, cancellationToken, missingIsEmpty: true);

        if (response is null)
        {
            return null;
        }

        var representation = ReadString(response.RootElement, "representation");

        if (string.IsNullOrWhiteSpace(representation))
        {
            return null;
        }

        var bounded = BoundRepresentationFacts(RepresentationFacts(representation), request.MaxCharacters);
        return new MemoryRecall(bounded.Facts, null, bounded.OmittedFacts);
    }

    public async Task ForgetConversation(MemoryScope scope, CancellationToken cancellationToken)
    {
        using var client = clients.CreateClient(HttpClientName);
        var workspace = WorkspacePath(scope.SpaceId, scope.PersonId);
        await DeleteSession(client, workspace, scope.ThreadId, cancellationToken);
    }

    public async Task ForgetPerson(MemoryPersonScope scope, CancellationToken cancellationToken)
    {
        using var client = clients.CreateClient(HttpClientName);
        var workspace = WorkspacePath(scope.SpaceId, scope.PersonId);

        // Deletion removes a session from the list immediately. Always drain the first page so none are skipped.
        while (true)
        {
            using var response = await Send(client, HttpMethod.Post, $"{workspace}/sessions/list?size=25",
                new { }, cancellationToken, missingIsEmpty: true);

            if (response is null)
            {
                return;
            }

            var items = ReadSessionIds(response.RootElement);
            if (items.Length == 0)
            {
                using var deleted = await Send(client, HttpMethod.Delete, workspace, null, cancellationToken,
                    missingIsEmpty: true);
                return;
            }

            foreach (var threadId in items)
            {
                await DeleteSession(client, workspace, threadId, cancellationToken);
            }
        }
    }

    public void Dispose() => provisioned.Dispose();

    #endregion

    #region Private Methods

    private async Task<Guid[]> ReadActiveThread(
        HttpClient client,
        string workspace,
        Guid threadId,
        CancellationToken cancellationToken)
    {
        using var response = await Send(client, HttpMethod.Post, $"{workspace}/sessions/list?size=1",
            new { filters = new { id = threadId.ToString("N") } }, cancellationToken, missingIsEmpty: true);

        return response is not null && ReadSessionIds(response.RootElement).Contains(threadId) ? [threadId] : [];
    }

    private static Guid[] ReadSessionIds(JsonElement value)
    {
        if (value.ValueKind is not JsonValueKind.Object || !value.TryGetProperty("items", out var items)
            || items.ValueKind is not JsonValueKind.Array)
        {
            throw MemoryProviderException.FromMalformedResponse();
        }

        return [.. items.EnumerateArray().Select(item =>
            Guid.TryParseExact(ReadString(item, "id"), "N", out var id)
                ? id
                : throw MemoryProviderException.FromMalformedResponse())];
    }

    private async Task EnsureSession(
        HttpClient client,
        string workspace,
        MemoryScope scope,
        CancellationToken cancellationToken)
    {
        var key = (workspace, scope.ThreadId);
        if (provisioned.TryGetValue(key, out _))
        {
            return;
        }

        var bot = scope.BotId.ToString("N");
        var peers = new Dictionary<string, object>
        {
            [scope.PersonId.ToString("N")] = new { observe_me = true, observe_others = false },
            [bot] = new { observe_me = false, observe_others = true },
        };

        // Honcho creates the workspace and peers as part of the session upsert.
        using var response = await Send(client, HttpMethod.Post, $"{workspace}/sessions",
            new
            {
                id = scope.ThreadId.ToString("N"),
                peers,
                configuration = new { summary = new { enabled = false } },
            }, cancellationToken);

        provisioned.Set(key, true, new MemoryCacheEntryOptions
        {
            Size = 1,
            AbsoluteExpirationRelativeToNow = TimeSpan.FromMinutes(30),
        });
    }

    private async Task DeleteSession(HttpClient client, string workspace, Guid threadId, CancellationToken cancellationToken)
    {
        using var response = await Send(client, HttpMethod.Delete, $"{workspace}/sessions/{threadId:N}",
            null, cancellationToken, missingIsEmpty: true);
        provisioned.Remove((workspace, threadId));
    }

    private async Task<JsonDocument?> Send(
        HttpClient client,
        HttpMethod method,
        string path,
        object? body,
        CancellationToken cancellationToken,
        bool missingIsEmpty = false)
    {
        var settings = options.Value;
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(settings.RequestTimeoutSeconds));
        using var request = new HttpRequestMessage(method, $"{settings.BaseUrl?.Trim().TrimEnd('/')}/{path}");

        if (!string.IsNullOrWhiteSpace(settings.ApiKey))
        {
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", settings.ApiKey.Trim());
        }

        if (body is not null)
        {
            request.Content = JsonContent.Create(body);
        }

        try
        {
            using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token);
            if (missingIsEmpty && response.StatusCode is HttpStatusCode.NotFound)
            {
                return null;
            }

            if (!response.IsSuccessStatusCode)
            {
                throw MemoryProviderException.FromStatus((int)response.StatusCode, response.Headers.RetryAfter?.Delta);
            }

            if (method == HttpMethod.Delete)
            {
                return null;
            }

            return await BoundedResponse.ReadJson(response.Content, settings.MaxResponseBytes, "response", timeout.Token);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw MemoryProviderException.FromTimeout();
        }
        catch (Exception exception) when (exception is HttpRequestException or IOException)
        {
            throw MemoryProviderException.FromNetwork();
        }
        catch (ModelProviderException)
        {
            throw MemoryProviderException.FromLimit("response");
        }
        catch (JsonException)
        {
            throw MemoryProviderException.FromMalformedResponse();
        }
    }

    private static string WorkspacePath(Guid spaceId, Guid personId)
    {
        // A workspace is the smallest resource Honcho can erase along with all of its peers and derived memory.
        var ids = $"{spaceId:N}{personId:N}";
        var hash = SHA256.HashData(Convert.FromHexString(ids));
        return $"v3/workspaces/{new Guid(hash.AsSpan(0, 16)):N}";
    }

    private static string ReadString(JsonElement value, string property) =>
        value.ValueKind is JsonValueKind.Object && value.TryGetProperty(property, out var text)
            && text.ValueKind is JsonValueKind.String
            ? text.GetString()!
            : throw MemoryProviderException.FromMalformedResponse();

    private static IReadOnlyList<string> RepresentationFacts(string representation)
    {
        var sourceLines = representation.Split('\n').Select(line => line.TrimEnd('\r')).ToArray();

        if (!sourceLines.Any(IsRepresentationHeading))
        {
            return [.. sourceLines.Where(line => !string.IsNullOrWhiteSpace(line)).Select(line => line.Trim()).Distinct()];
        }

        List<RepresentationFact> facts = [];
        List<string> lines = [];
        var insideSection = false;

        foreach (var line in sourceLines)
        {
            if (IsRepresentationHeading(line))
            {
                AddRepresentationFact(facts, lines);
                insideSection = true;
                continue;
            }

            if (!insideSection)
            {
                continue;
            }

            if (IsObservationStart(line))
            {
                AddRepresentationFact(facts, lines);
            }

            if (lines.Count > 0 || !string.IsNullOrWhiteSpace(line))
            {
                lines.Add(line.Trim());
            }
        }

        AddRepresentationFact(facts, lines);
        return [.. facts
            .OrderByDescending(fact => fact.Timestamp, StringComparer.Ordinal)
            .DistinctBy(fact => fact.Text)
            .Select(fact => fact.Text)];
    }

    private static void AddRepresentationFact(List<RepresentationFact> facts, List<string> lines)
    {
        while (lines.Count > 0 && lines[^1].Length == 0)
        {
            lines.RemoveAt(lines.Count - 1);
        }

        if (lines.Count == 0)
        {
            return;
        }

        var text = string.Join('\n', lines);
        var timestamp = IsTimestampObservation(text) ? text[1..20] : null;
        facts.Add(new RepresentationFact(text, timestamp));
        lines.Clear();
    }

    private static bool IsRepresentationHeading(string line) =>
        line is "## Explicit Observations"
            or "## Deductive Observations"
            or "## Inductive Observations"
            or "## Contradictions";

    private static bool IsObservationStart(string line)
    {
        var trimmed = line.TrimStart();
        return IsTimestampObservation(trimmed)
            || trimmed.StartsWith("**Pattern** [", StringComparison.Ordinal)
            || trimmed.StartsWith("**CONTRADICTION**:", StringComparison.Ordinal);
    }

    private static bool IsTimestampObservation(string line)
    {
        if (line.Length < 22 || line[0] != '[' || line[20] != ']' || line[21] != ' ')
        {
            return false;
        }

        var timestamp = line.AsSpan(1, 19);

        for (var index = 0; index < timestamp.Length; index++)
        {
            var separator = index switch
            {
                4 or 7 => '-',
                10 => ' ',
                13 or 16 => ':',
                _ => (char?)null,
            };

            if (separator is { } expected)
            {
                if (timestamp[index] != expected)
                {
                    return false;
                }

                continue;
            }

            if (!char.IsAsciiDigit(timestamp[index]))
            {
                return false;
            }
        }

        return true;
    }

    private static BoundedFacts BoundRepresentationFacts(IReadOnlyList<string> facts, int maxCharacters)
    {
        List<string> normalized = [.. facts.Select(NoteText.Flatten).Where(fact => fact.Length > 0)];
        var allowance = RecallTextBudget.FactsAllowance(maxCharacters, normalized);
        List<string> shown = [];
        var used = 0;

        foreach (var fact in normalized)
        {
            var cost = RecallTextBudget.FactLineCharacters(fact) + (shown.Count > 0 ? 1 : 0);

            if (used + cost <= allowance)
            {
                shown.Add(fact);
                used += cost;
            }
        }

        return new BoundedFacts(shown, normalized.Count - shown.Count);
    }

    private static IEnumerable<object> Messages(MemoryScope scope, IReadOnlyList<MemoryTurn> turns)
    {
        foreach (var turn in turns)
        {
            var author = (turn.Speaker is MemorySpeaker.Person ? scope.PersonId : scope.BotId).ToString("N");
            var text = turn.Text.AsMemory();
            do
            {
                var length = CharacterCount(text.Span, MessageCharacters);
                yield return new { peer_id = author, content = text[..length].ToString(), created_at = turn.At };
                text = text[length..];
            }
            while (!text.IsEmpty);
        }
    }

    private static string Truncate(string text, int length) => text[..CharacterCount(text.AsSpan(), length)];

    private static int CharacterCount(ReadOnlySpan<char> text, int limit)
    {
        var length = Math.Min(text.Length, limit);
        return length > 0 && length < text.Length && char.IsHighSurrogate(text[length - 1]) ? length - 1 : length;
    }

    #endregion

    #region Nested Types

    private sealed record BoundedFacts(IReadOnlyList<string> Facts, int OmittedFacts);

    private sealed record RepresentationFact(string Text, string? Timestamp);

    #endregion
}
