namespace Drover.Engine.Phone;

/// <summary>One in-process reservation per paired SIM. Losing the process drops pending calls without redialing.</summary>
public sealed class CellularCalls(
    TimeProvider time,
    RunScopes scopes,
    IOptions<DeploymentPolicyOptions> deployment,
    VoiceService? voice = null) : IDisposable
{
    #region Private Fields

    private const int MaxGuidanceCharacters = 1_000;
    private ITimer? cleanup;
    private readonly Lock gate = new();
    private readonly Dictionary<Guid, (Handset Phone, DateTimeOffset Seen, CellularPreferences Preferences)> phones = [];
    private readonly Dictionary<string, Session> calls = [];
    private readonly Dictionary<Guid, TaskCompletionSource> waiting = [];

    #endregion

    #region Public Methods

    public Guid? Device(Guid spaceId, Guid userId)
    {
        lock (gate)
        {
            Prune();
            return Single(spaceId, userId)?.Id;
        }
    }

    public bool Ready(Guid spaceId, Guid userId) => Device(spaceId, userId) is not null;

    public bool HasHistory(Guid spaceId, Guid userId)
    {
        lock (gate)
        {
            Prune();
            return calls.Values.Any(call => call.Phone.OwnedBy(spaceId, userId));
        }
    }

    public CellularPreferences Preferences(Guid connectorId)
    {
        lock (gate)
        {
            Prune();
            return phones.TryGetValue(connectorId, out var seen) ? seen.Preferences : default;
        }
    }

    public async Task<CellularOffer?> WaitForOffer(
        Guid spaceId,
        Guid userId,
        Guid connectorId,
        Guid stamp,
        string build,
        Guid session,
        bool wait,
        CancellationToken cancellationToken,
        CellularPreferences preferences = default)
    {
        var phone = new Handset(spaceId, userId, connectorId, stamp, build, session);
        var signal = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (gate)
        {
            cancellationToken.ThrowIfCancellationRequested();
            Prune();
            if (!deployment.Value.Rules.AllowPhoneCalls || string.IsNullOrWhiteSpace(build)
                || session == Guid.Empty || build.Length > 256 || build.Any(char.IsControl))
            {
                return null;
            }

            if (!phones.TryGetValue(connectorId, out var seen) || seen.Phone != phone)
            {
                foreach (var active in calls.Values.Where(call => call.Phone.Id == connectorId && call.Phone != phone && !call.Ended))
                {
                    active.Finish(time.GetUtcNow());
                }
            }

            phones[connectorId] = (phone, time.GetUtcNow(), preferences);

            if (waiting.Remove(connectorId, out var previous))
            {
                previous.TrySetResult();
            }

            var ready = Queued(phone);
            if (ready is not null || !wait)
            {
                return ready;
            }

            waiting.Add(connectorId, signal);
        }

        try
        {
            using var timeout = time.CreateTimer(_ => signal.TrySetResult(), null, TimeSpan.FromSeconds(10), Timeout.InfiniteTimeSpan);
            await signal.Task.WaitAsync(cancellationToken);
            lock (gate)
            {
                Prune();
                return waiting.GetValueOrDefault(connectorId) == signal && deployment.Value.Rules.AllowPhoneCalls
                    ? Queued(phone)
                    : null;
            }
        }
        finally
        {
            lock (gate)
            {
                if (waiting.GetValueOrDefault(connectorId) == signal)
                {
                    waiting.Remove(connectorId);
                }
            }
        }
    }

    public Task<PlacedPhoneCall> Place(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid toolCallId,
        PlacePhoneCallRequest request,
        Guid? expectedDevice,
        Guid runId,
        CancellationToken cancellationToken)
        => Place(
            spaceId,
            userId,
            botId,
            toolCallId,
            request,
            expectedDevice,
            runId,
            Guid.Empty,
            cancellationToken);

    public async Task<PlacedPhoneCall> Place(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid toolCallId,
        PlacePhoneCallRequest request,
        Guid? expectedDevice,
        Guid runId,
        Guid threadId,
        CancellationToken cancellationToken)
    {
        PhoneNumberRules.EnsureCallable(request.PhoneNumber);
        var rules = deployment.Value.Rules;
        var minutes = Math.Min(Math.Min(rules.MaxCallMinutes, rules.MaxPhoneCallMinutes), Math.Min(request.MaxDurationMinutes ?? 10, 10));
        if (!rules.AllowPhoneCalls || minutes < 1 || toolCallId == Guid.Empty || voice is null)
        {
            throw Refused("Cellular calling is unavailable.");
        }

        Handset phone;
        lock (gate)
        {
            Prune();
            phone = Single(spaceId, userId) ?? throw Refused("Enable cellular calling on one paired Android phone.");
            if (expectedDevice is { } expected && expected != phone.Id)
            {
                throw Refused("The selected phone changed. Request a new call.");
            }

            CheckAvailable(phone, toolCallId);
        }

        if (!await Allowed(phone, runId, cancellationToken))
        {
            throw Refused("This bot cannot use the selected phone.");
        }

        var choice = await voice.ResolveCellular(spaceId, userId, botId, request.Voice, cancellationToken);
        if (choice?.Voice is not { Length: > 0 } selected)
        {
            throw Refused("Choose a voice available on a connected Live model.");
        }

        lock (gate)
        {
            cancellationToken.ThrowIfCancellationRequested();
            Prune();
            if (Single(spaceId, userId) != phone)
            {
                throw Refused("The paired phone changed or went offline.");
            }

            CheckAvailable(phone, toolCallId);
            var now = time.GetUtcNow();
            var offer = new CellularOffer(toolCallId, phone.Id, spaceId, choice.ConnectionId, choice.Model,
                selected, request.PhoneNumber, phone.Build, now.AddMinutes(minutes))
            {
                FromBot = true,
            };
            var id = Id(toolCallId);
            cleanup ??= time.CreateTimer(_ => Sweep(), null, TimeSpan.FromMinutes(1), TimeSpan.FromMinutes(1));
            calls.Add(id, new Session(phone, offer, botId, runId, threadId, request, now));
            waiting.GetValueOrDefault(phone.Id)?.TrySetResult();
            return new PlacedPhoneCall(id, PhoneCallStatus.Queued);
        }
    }

    public PhoneCallDetails Read(Guid spaceId, Guid userId, string callId)
    {
        lock (gate)
        {
            Prune();
            if (!calls.TryGetValue(callId, out var call) || !call.Phone.OwnedBy(spaceId, userId))
            {
                throw new PhoneCallerException(PhoneCallerFailure.NotFound, "This cellular call is unavailable or its transcript expired.");
            }

            var duration = call.Started is { } started ? (int?)((call.End ?? time.GetUtcNow()) - started).TotalSeconds : null;
            return new PhoneCallDetails(callId, call.Status, call.Ended, duration, null, null, [.. call.Turns]);
        }
    }

    public CellularOffer? Pending(Guid spaceId, Guid userId, Guid connectorId, Guid stamp)
    {
        lock (gate)
        {
            Prune();
            return calls.Values.FirstOrDefault(call => call.Phone.OwnedBy(spaceId, userId)
                && call.Phone.Id == connectorId && call.Phone.Stamp == stamp && !call.Ended && !call.Claimed)?.Offer;
        }
    }

    public async Task<PlacePhoneCallRequest?> Claim(CellularOffer offer, CancellationToken cancellationToken)
    {
        Session call;
        lock (gate)
        {
            Prune();
            if (!calls.TryGetValue(Id(offer.RequestId), out var found) || found.Offer != offer || found.Claimed || found.Ended)
            {
                return null;
            }

            call = found;
        }

        if (!await Allowed(call.Phone, call.RunId, cancellationToken))
        {
            return null;
        }

        lock (gate)
        {
            Prune();
            if (call.Ended || call.Claimed || !deployment.Value.Rules.AllowPhoneCalls
                || !phones.TryGetValue(call.Phone.Id, out var active) || active.Phone != call.Phone)
            {
                return null;
            }

            call.Claimed = true;
            return call.Request;
        }
    }

    public async Task<bool> StillAllowed(CellularOffer offer, CancellationToken cancellationToken)
    {
        Session? call;
        lock (gate)
        {
            call = Find(offer);
        }

        return call is not null && await Allowed(call.Phone, call.RunId, cancellationToken) && Current(offer);
    }

    public bool Current(CellularOffer offer)
    {
        lock (gate)
        {
            return deployment.Value.Rules.AllowPhoneCalls && offer.ExpiresAt > time.GetUtcNow()
                && Find(offer) is { Claimed: true, Ended: false };
        }
    }

    public void Connected(CellularOffer offer)
    {
        lock (gate)
        {
            if (Find(offer) is { Claimed: true, Ended: false } call)
            {
                call.Started = time.GetUtcNow();
                call.Status = PhoneCallStatus.InProgress;
            }
        }
    }

    public void Append(CellularOffer offer, PhoneCallTurn turn)
    {
        lock (gate)
        {
            if (Find(offer) is { Status: PhoneCallStatus.InProgress } call
                && call.Characters <= 20_000 && !string.IsNullOrWhiteSpace(turn.Text))
            {
                // Keep one character beyond the tool limit so phone.transcript can report truncation.
                var text = turn.Text[..Math.Min(turn.Text.Length, 20_001 - call.Characters)];
                call.Turns.Add(turn with { Text = text });
                call.Characters += text.Length;
            }
        }
    }

    public void QueueGuidance(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid threadId,
        string callId,
        string guidance)
    {
        lock (gate)
        {
            Prune();
            if (!deployment.Value.Rules.AllowPhoneCalls
                || !calls.TryGetValue(callId, out var call)
                || !call.Phone.OwnedBy(spaceId, userId)
                || call.BotId != botId
                || call.ThreadId != threadId
                || call.Status is not PhoneCallStatus.InProgress
                || string.IsNullOrWhiteSpace(guidance)
                || guidance.Length > MaxGuidanceCharacters
                || guidance.Any(char.IsControl)
                || call.Guidance is not null)
            {
                throw Refused("This call cannot accept guidance now.");
            }

            call.Guidance = guidance;
        }
    }

    public string? TakeGuidance(CellularOffer offer)
    {
        lock (gate)
        {
            if (!deployment.Value.Rules.AllowPhoneCalls
                || Find(offer) is not { Status: PhoneCallStatus.InProgress } call)
            {
                return null;
            }

            var guidance = call.Guidance;
            call.Guidance = null;
            return guidance;
        }
    }

    public void Finish(CellularOffer offer, bool failed = false)
    {
        lock (gate)
        {
            if (Find(offer) is { Claimed: true, Ended: false } call)
            {
                call.Finish(time.GetUtcNow(), failed);
            }
        }
    }

    #endregion

    #region Interface Implementations

    public void Dispose() => cleanup?.Dispose();

    #endregion

    #region Private Methods

    private CellularOffer? Queued(Handset phone) =>
        calls.Values.FirstOrDefault(call => call.Phone == phone && !call.Claimed && !call.Ended)?.Offer;

    private void Sweep()
    {
        lock (gate)
        {
            Prune();
        }
    }


    private static string Id(Guid requestId) => $"sim-{requestId:N}";

    private static PhoneCallerException Refused(string message) => new(PhoneCallerFailure.Refused, message);

    private Session? Find(CellularOffer offer) =>
        calls.TryGetValue(Id(offer.RequestId), out var call) && call.Offer == offer ? call : null;

    private Handset? Single(Guid spaceId, Guid userId)
    {
        var matching = phones.Values.Select(entry => entry.Phone).Where(phone => phone.OwnedBy(spaceId, userId)).Take(2).ToList();
        return matching.Count == 1 ? matching[0] : null;
    }

    private void CheckAvailable(Handset phone, Guid toolCallId)
    {
        if (calls.ContainsKey(Id(toolCallId)) || calls.Count >= 2048
            || calls.Values.Any(call => call.Phone.Id == phone.Id && !call.Ended))
        {
            throw Refused("The phone is busy or the call was already requested.");
        }
    }

    private Task<bool> Allowed(Handset phone, Guid runId, CancellationToken cancellationToken) =>
        scopes.For(phone.SpaceId, phone.UserId).Transact(async services =>
        {
            var reach = await LocalReach.Read(services, runId, id => id == phone.Id, time.GetUtcNow(), cancellationToken);
            return !reach.Shared && reach.Usable.Any(item => item.Connector.Id == phone.Id
                && item.Connector.Platform == "android" && item.Connector.AudienceUserId == phone.UserId
                && item.Connector.CredentialStamp == phone.Stamp);
        }, cancellationToken);

    private void Prune()
    {
        var now = time.GetUtcNow();
        foreach (var phone in phones.Values.Where(phone => now - phone.Seen >= TimeSpan.FromSeconds(20)).ToList())
        {
            phones.Remove(phone.Phone.Id);
        }

        foreach (var (id, call) in calls.ToArray())
        {
            if (call.End is { } end && now - end >= TimeSpan.FromMinutes(30))
            {
                calls.Remove(id);
            }
            else if (!call.Ended && (now >= call.Offer.ExpiresAt || (!call.Claimed && now - call.Created >= TimeSpan.FromSeconds(20))))
            {
                call.Finish(now);
            }
        }
    }

    #endregion

    #region Nested Types

    private sealed record Handset(Guid SpaceId, Guid UserId, Guid Id, Guid Stamp, string Build, Guid SessionId)
    {

        public bool OwnedBy(Guid spaceId, Guid userId) => SpaceId == spaceId && UserId == userId;
    }

    private sealed class Session(
        Handset phone,
        CellularOffer offer,
        Guid botId,
        Guid runId,
        Guid threadId,
        PlacePhoneCallRequest request,
        DateTimeOffset created)
    {
        #region Properties

        public Handset Phone => phone;
        public CellularOffer Offer => offer;
        public Guid BotId => botId;
        public Guid RunId => runId;
        public Guid ThreadId => threadId;
        public PlacePhoneCallRequest Request => request;
        public DateTimeOffset Created => created;
        public bool Claimed { get; set; }
        public DateTimeOffset? Started { get; set; }
        public DateTimeOffset? End { get; private set; }
        public bool Ended => End is not null;
        public PhoneCallStatus Status { get; set; } = PhoneCallStatus.Queued;
        public List<PhoneCallTurn> Turns { get; } = [];
        public int Characters { get; set; }
        public string? Guidance { get; set; }

        #endregion

        #region Public Methods

        public void Finish(DateTimeOffset now, bool failed = false)
        {
            Guidance = null;
            End = now;
            Status = failed || Started is null ? PhoneCallStatus.Failed : PhoneCallStatus.Completed;
        }

        #endregion
    }

    #endregion
}

/// <summary>The paired phone's SIM call switches as last reported during polling. Null preserves the safe default.</summary>
public readonly record struct CellularPreferences(bool? AnnounceAsAi = null, bool? AskBeforeContinuing = null);
