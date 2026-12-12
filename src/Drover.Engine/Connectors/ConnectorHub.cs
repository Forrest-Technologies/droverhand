namespace Drover.Engine.Connectors;

/// <summary>
/// In-process wake and output hub for local connectors: tracks open long-poll claims (which count as connected), wakes
/// waiting claims when a job commits, forwards streamed output in arrival order, wakes waiting tool calls on claim,
/// heartbeat, result, or cancellation, carries a screen result's picture to the waiting call without storing it, and
/// ends open claims and live jobs immediately when a connector or member is removed.
/// </summary>
public sealed class ConnectorHub
{
    #region Private Fields

    private readonly Lock gate = new();

    private readonly Dictionary<Guid, List<ClaimWaiter>> claimsByConnector = [];

    private readonly Dictionary<Guid, List<TaskCompletionSource>> claimEnteredWaiters = [];

    private readonly Dictionary<Guid, LiveJob> liveJobs = [];

    private readonly Dictionary<Guid, List<LiveJob>> jobsByConnector = [];

    #endregion

    #region Public Methods

    /// <summary>Whether <paramref name="connectorId"/> currently holds at least one open claim request.</summary>
    public bool HasOpenClaim(Guid connectorId)
    {
        lock (gate)
        {
            return claimsByConnector.TryGetValue(connectorId, out var claims) && claims.Count > 0;
        }
    }

    /// <summary>Browser input is never resumed for an orphaned job left behind by a restart.</summary>
    public bool HasLiveJob(Guid jobId, Guid connectorId)
    {
        lock (gate)
        {
            return liveJobs.TryGetValue(jobId, out var job) && job.ConnectorId == connectorId;
        }
    }

    /// <summary>Registers an open long-poll claim for <paramref name="connectorId"/> until disposed.</summary>
    public ClaimWaiter EnterClaim(Guid spaceId, Guid userId, Guid connectorId)
    {
        List<TaskCompletionSource>? entered = null;
        var claim = new ClaimWaiter(this, spaceId, userId, connectorId);

        lock (gate)
        {
            if (!claimsByConnector.TryGetValue(connectorId, out var list))
            {
                list = [];
                claimsByConnector[connectorId] = list;
            }

            list.Add(claim);

            if (claimEnteredWaiters.Remove(connectorId, out var waiters))
            {
                entered = waiters;
            }
        }

        CompleteAll(entered);
        return claim;
    }

    /// <summary>Registers a live tool-call job before its row is inserted, so wakes and output are never missed.</summary>
    public LiveJob RegisterJob(
        Guid jobId,
        Guid connectorId,
        Guid spaceId,
        Guid userId,
        int maxOutputChars,
        bool takesPicture)
    {
        var job = new LiveJob(this, jobId, connectorId, spaceId, userId, maxOutputChars, takesPicture);

        lock (gate)
        {
            liveJobs[jobId] = job;

            if (!jobsByConnector.TryGetValue(connectorId, out var list))
            {
                list = [];
                jobsByConnector[connectorId] = list;
            }

            list.Add(job);
        }

        return job;
    }

    /// <summary>Wakes every waiting claim for <paramref name="connectorId"/> after a job insert commits.</summary>
    public void NotifyJobQueued(Guid connectorId)
    {
        List<TaskCompletionSource> signals = [];

        lock (gate)
        {
            if (claimsByConnector.TryGetValue(connectorId, out var claims))
            {
                foreach (var claim in claims)
                {
                    claim.SignalUnderLock(signals);
                }
            }
        }

        CompleteAll(signals);
    }

    /// <summary>Wakes the waiting call when its job is claimed, recording the initial lease deadline.</summary>
    public void NotifyJobClaimed(Guid jobId, DateTimeOffset leaseExpiresAt)
    {
        TaskCompletionSource? signal = null;

        lock (gate)
        {
            if (liveJobs.TryGetValue(jobId, out var job))
            {
                signal = job.MarkClaimedUnderLock(leaseExpiresAt);
            }
        }

        signal?.TrySetResult();
    }

    /// <summary>Wakes the waiting call after a heartbeat commits and extends the lease deadline.</summary>
    public void NotifyHeartbeat(Guid jobId, DateTimeOffset leaseExpiresAt)
    {
        TaskCompletionSource? signal = null;

        lock (gate)
        {
            if (liveJobs.TryGetValue(jobId, out var job))
            {
                signal = job.RenewLeaseUnderLock(leaseExpiresAt);
            }
        }

        signal?.TrySetResult();
    }

    /// <summary>Wakes the waiting call after a result commits to the job row.</summary>
    public void NotifyJobCompleted(Guid jobId)
    {
        TaskCompletionSource? signal = null;

        lock (gate)
        {
            if (liveJobs.TryGetValue(jobId, out var job))
            {
                signal = job.MarkCompletedUnderLock();
            }
        }

        signal?.TrySetResult();
    }

    /// <summary>Wakes the waiting call when its job is cancelled (for example because the tool call was interrupted).</summary>
    public void NotifyJobCancelled(Guid jobId)
    {
        TaskCompletionSource? signal = null;

        lock (gate)
        {
            if (liveJobs.TryGetValue(jobId, out var job))
            {
                signal = job.MarkCancelledUnderLock();
            }
        }

        signal?.TrySetResult();
    }

    /// <summary>
    /// Hands a screen result's picture to the call waiting on <paramref name="jobId"/>, before the result commits, so
    /// the picture is there however the call learns the job is done. The picture is held only when the waiting job
    /// belongs to this very connector, space and person, so no other connector's result can reach it. With no such
    /// waiter the bytes are not kept anywhere.
    /// </summary>
    public PictureOffer OfferPicture(
        Guid jobId,
        Guid connectorId,
        Guid spaceId,
        Guid userId,
        Guid claimId,
        byte[] picture)
    {
        lock (gate)
        {
            if (!liveJobs.TryGetValue(jobId, out var job)
                || job.ConnectorId != connectorId
                || job.SpaceId != spaceId
                || job.UserId != userId)
            {
                return PictureOffer.NoWaiter;
            }

            return job.HoldPictureUnderLock(claimId, picture) ? PictureOffer.Held : PictureOffer.NotWanted;
        }
    }

    /// <summary>Drops <paramref name="picture"/> again when its result did not commit.</summary>
    public void WithdrawPicture(Guid jobId, byte[] picture)
    {
        lock (gate)
        {
            if (liveJobs.TryGetValue(jobId, out var job))
            {
                job.DropPictureUnderLock(picture);
            }
        }
    }

    /// <summary>Queues one output chunk in arrival order for <paramref name="jobId"/>, dropping text past its cap.</summary>
    public void PublishOutput(Guid jobId, string stream, string text)
    {
        LiveJob? job;

        lock (gate)
        {
            liveJobs.TryGetValue(jobId, out job);
        }

        job?.EnqueueOutput(stream, text);
    }

    /// <summary>
    /// Ends every open claim for <paramref name="connectorId"/> (returning 401) and wakes every live job for it so it
    /// fails at once. Called after the connector removal commits.
    /// </summary>
    public void NotifyConnectorRemoved(Guid connectorId)
    {
        List<TaskCompletionSource> signals = [];

        lock (gate)
        {
            if (claimsByConnector.TryGetValue(connectorId, out var claims))
            {
                foreach (var claim in claims)
                {
                    claim.MarkRemovedUnderLock(signals);
                }
            }

            if (jobsByConnector.TryGetValue(connectorId, out var jobs))
            {
                foreach (var job in jobs)
                {
                    job.MarkConnectorRemovedUnderLock(signals);
                }
            }
        }

        CompleteAll(signals);
    }

    /// <summary>
    /// Ends every open claim and wakes every live job belonging to <paramref name="userId"/> in
    /// <paramref name="spaceId"/> after their membership removal commits.
    /// </summary>
    public void NotifyMemberRemoved(Guid spaceId, Guid userId)
    {
        List<TaskCompletionSource> signals = [];

        lock (gate)
        {
            foreach (var claims in claimsByConnector.Values)
            {
                foreach (var claim in claims)
                {
                    if (claim.SpaceId == spaceId && claim.UserId == userId)
                    {
                        claim.MarkRemovedUnderLock(signals);
                    }
                }
            }

            foreach (var job in liveJobs.Values)
            {
                if (job.SpaceId == spaceId && job.UserId == userId)
                {
                    job.MarkConnectorRemovedUnderLock(signals);
                }
            }
        }

        CompleteAll(signals);
    }

    #endregion

    #region Test Support

    /// <summary>How many open claims for <paramref name="connectorId"/> are parked waiting. Not used outside tests.</summary>
    internal int WaitingClaimCount(Guid connectorId)
    {
        lock (gate)
        {
            return claimsByConnector.TryGetValue(connectorId, out var claims)
                ? claims.Count(claim => claim.IsWaitingUnderLock)
                : 0;
        }
    }

    /// <summary>Completes once <paramref name="connectorId"/> has at least one open claim. Not used outside tests.</summary>
    internal Task WaitForOpenClaim(Guid connectorId, CancellationToken cancellationToken)
    {
        TaskCompletionSource waiter;

        lock (gate)
        {
            if (claimsByConnector.TryGetValue(connectorId, out var claims) && claims.Count > 0)
            {
                return Task.CompletedTask;
            }

            waiter = NewSignal();

            if (!claimEnteredWaiters.TryGetValue(connectorId, out var list))
            {
                list = [];
                claimEnteredWaiters[connectorId] = list;
            }

            list.Add(waiter);
        }

        return waiter.Task.WaitAsync(cancellationToken);
    }

    #endregion

    #region Private Methods

    private void LeaveClaim(ClaimWaiter claim)
    {
        lock (gate)
        {
            if (claimsByConnector.TryGetValue(claim.ConnectorId, out var list))
            {
                list.Remove(claim);

                if (list.Count == 0)
                {
                    claimsByConnector.Remove(claim.ConnectorId);
                }
            }
        }
    }

    private void UnregisterJob(LiveJob job)
    {
        lock (gate)
        {
            liveJobs.Remove(job.JobId);

            if (jobsByConnector.TryGetValue(job.ConnectorId, out var list))
            {
                list.Remove(job);

                if (list.Count == 0)
                {
                    jobsByConnector.Remove(job.ConnectorId);
                }
            }
        }
    }

    private static TaskCompletionSource NewSignal() =>
        new(TaskCreationOptions.RunContinuationsAsynchronously);

    private static void CompleteAll(List<TaskCompletionSource>? signals)
    {
        if (signals is null)
        {
            return;
        }

        foreach (var signal in signals)
        {
            signal.TrySetResult();
        }
    }

    #endregion

    #region Nested Types

    /// <summary>One open long-poll claim registered in <see cref="ConnectorHub"/>.</summary>
    public sealed class ClaimWaiter : IDisposable
    {
        #region Private Fields

        private readonly ConnectorHub hub;

        private bool pendingSignal;

        private bool removed;

        private bool waiting;

        private TaskCompletionSource? waiter;

        private bool disposed;

        #endregion

        #region Constructors

        internal ClaimWaiter(ConnectorHub hub, Guid spaceId, Guid userId, Guid connectorId)
        {
            this.hub = hub;
            SpaceId = spaceId;
            UserId = userId;
            ConnectorId = connectorId;
        }

        #endregion

        #region Properties

        public Guid SpaceId { get; }

        public Guid UserId { get; }

        public Guid ConnectorId { get; }

        public bool IsRemoved
        {
            get
            {
                lock (hub.gate)
                {
                    return removed;
                }
            }
        }

        #endregion

        #region Public Methods

        /// <summary>
        /// Arms the wake signal BEFORE reading the database, so a job queued or connector removed between the read and
        /// the wait still wakes immediately.
        /// </summary>
        public Task PrepareWait()
        {
            lock (hub.gate)
            {
                if (removed)
                {
                    return Task.CompletedTask;
                }

                if (pendingSignal)
                {
                    pendingSignal = false;
                    return Task.CompletedTask;
                }

                waiter ??= NewSignal();
                return waiter.Task;
            }
        }

        #endregion

        #region Interface Implementations

        public void Dispose()
        {
            if (disposed)
            {
                return;
            }

            disposed = true;
            hub.LeaveClaim(this);
        }

        #endregion

        #region Internal Methods

        internal bool IsWaitingUnderLock => waiting;

        internal void MarkWaiting(bool value)
        {
            lock (hub.gate)
            {
                waiting = value;
            }
        }

        internal void SignalUnderLock(List<TaskCompletionSource> signals)
        {
            pendingSignal = true;

            if (waiter is { } current)
            {
                waiter = null;
                signals.Add(current);
            }
        }

        internal void MarkRemovedUnderLock(List<TaskCompletionSource> signals)
        {
            removed = true;
            SignalUnderLock(signals);
        }

        #endregion
    }


    /// <summary>What became of a picture offered to a waiting call.</summary>
    public enum PictureOffer
    {
        Held,
        NoWaiter,
        NotWanted,
    }


    /// <summary>Snapshot of a live job's in-process wake state.</summary>
    public readonly record struct LiveJobState(
        bool Claimed,
        DateTimeOffset? LeaseExpiresAt,
        bool Completed,
        bool ConnectorRemoved,
        bool Cancelled);


    /// <summary>In-process state for one waiting connector job: wake signals and ordered, capped output.</summary>
    public sealed class LiveJob : IDisposable
    {
        #region Private Fields

        private readonly ConnectorHub hub;

        private readonly Lock outputLock = new();

        private readonly Channel<ToolOutputChunk> outputChannel = Channel.CreateUnbounded<ToolOutputChunk>(
            new UnboundedChannelOptions { SingleReader = true, SingleWriter = false });

        private readonly bool takesPicture;

        private byte[]? picture;

        private Guid pictureClaimId;

        private int remainingOutputChars;

        private bool outputTruncated;

        private bool outputClosed;

        private bool claimed;

        private DateTimeOffset? leaseExpiresAt;

        private bool completed;

        private bool connectorRemoved;

        private bool cancelled;

        private bool pendingWake;

        private TaskCompletionSource? wake;

        private bool disposed;

        #endregion

        #region Constructors

        internal LiveJob(
            ConnectorHub hub,
            Guid jobId,
            Guid connectorId,
            Guid spaceId,
            Guid userId,
            int maxOutputChars,
            bool takesPicture)
        {
            this.hub = hub;
            this.takesPicture = takesPicture;
            JobId = jobId;
            ConnectorId = connectorId;
            SpaceId = spaceId;
            UserId = userId;
            remainingOutputChars = Math.Max(0, maxOutputChars);
        }

        #endregion

        #region Properties

        public Guid JobId { get; }

        public Guid ConnectorId { get; }

        public Guid SpaceId { get; }

        public Guid UserId { get; }

        public bool OutputTruncated
        {
            get
            {
                lock (outputLock)
                {
                    return outputTruncated;
                }
            }
        }

        #endregion

        #region Public Methods

        public LiveJobState ReadState()
        {
            lock (hub.gate)
            {
                return new LiveJobState(claimed, leaseExpiresAt, completed, connectorRemoved, cancelled);
            }
        }

        public Task PrepareWait()
        {
            lock (hub.gate)
            {
                if (completed || connectorRemoved || cancelled)
                {
                    return Task.CompletedTask;
                }

                if (pendingWake)
                {
                    pendingWake = false;
                    return Task.CompletedTask;
                }

                wake ??= NewSignal();
                return wake.Task;
            }
        }

        public void SyncClaimed(DateTimeOffset lease)
        {
            TaskCompletionSource? signal;

            lock (hub.gate)
            {
                signal = MarkClaimedUnderLock(lease);
            }

            signal?.TrySetResult();
        }

        public void SyncCompleted()
        {
            TaskCompletionSource? signal;

            lock (hub.gate)
            {
                signal = MarkCompletedUnderLock();
            }

            signal?.TrySetResult();
        }

        /// <summary>
        /// Takes the picture that came with the result of the claim that completed the job, or null when there is
        /// none. The picture is handed over once and no longer held here.
        /// </summary>
        public byte[]? TakePicture(Guid? claimId)
        {
            lock (hub.gate)
            {
                var taken = claimId == pictureClaimId ? picture : null;
                picture = null;
                return taken;
            }
        }

        public IAsyncEnumerable<ToolOutputChunk> ReadOutput() => outputChannel.Reader.ReadAllAsync();

        public void CompleteOutput()
        {
            lock (outputLock)
            {
                if (!outputClosed)
                {
                    outputClosed = true;
                    outputChannel.Writer.TryComplete();
                }
            }
        }

        #endregion

        #region Interface Implementations

        public void Dispose()
        {
            if (disposed)
            {
                return;
            }

            disposed = true;
            CompleteOutput();
            hub.UnregisterJob(this);
            TakePicture(null);
        }

        #endregion

        #region Internal Methods

        internal bool HoldPictureUnderLock(Guid claimId, byte[] offered)
        {
            if (!takesPicture)
            {
                return false;
            }

            picture = offered;
            pictureClaimId = claimId;
            return true;
        }

        internal void DropPictureUnderLock(byte[] offered)
        {
            if (ReferenceEquals(picture, offered))
            {
                picture = null;
            }
        }

        internal void EnqueueOutput(string stream, string text)
        {
            lock (outputLock)
            {
                if (outputClosed || text.Length == 0)
                {
                    return;
                }

                // PostgreSQL JSONB cannot store U+0000. Replace it before streaming to tool.output events.
                var clean = text.Replace('\0', '\uFFFD');

                if (remainingOutputChars <= 0)
                {
                    outputTruncated = true;
                    return;
                }

                if (clean.Length > remainingOutputChars)
                {
                    var slice = clean[..remainingOutputChars];
                    remainingOutputChars = 0;
                    outputTruncated = true;
                    outputChannel.Writer.TryWrite(new ToolOutputChunk(stream, slice));
                    return;
                }

                remainingOutputChars -= clean.Length;
                outputChannel.Writer.TryWrite(new ToolOutputChunk(stream, clean));
            }
        }

        internal TaskCompletionSource? MarkClaimedUnderLock(DateTimeOffset lease)
        {
            claimed = true;

            if (leaseExpiresAt is null || lease > leaseExpiresAt)
            {
                leaseExpiresAt = lease;
            }

            return TakeWakeUnderLock();
        }

        internal TaskCompletionSource? RenewLeaseUnderLock(DateTimeOffset lease)
        {
            claimed = true;

            if (leaseExpiresAt is null || lease > leaseExpiresAt)
            {
                leaseExpiresAt = lease;
            }

            return TakeWakeUnderLock();
        }

        internal TaskCompletionSource? MarkCompletedUnderLock()
        {
            completed = true;
            return TakeWakeUnderLock();
        }

        internal TaskCompletionSource? MarkCancelledUnderLock()
        {
            cancelled = true;
            return TakeWakeUnderLock();
        }

        internal void MarkConnectorRemovedUnderLock(List<TaskCompletionSource> signals)
        {
            connectorRemoved = true;

            if (TakeWakeUnderLock() is { } signal)
            {
                signals.Add(signal);
            }
        }

        private TaskCompletionSource? TakeWakeUnderLock()
        {
            pendingWake = true;

            if (wake is { } current)
            {
                wake = null;
                return current;
            }

            return null;
        }

        #endregion
    }

    #endregion
}
