namespace Drover.Engine.Accounts;

/// <summary>
/// Creating accounts and checking credentials. Both run before any space is chosen, so this service opens its
/// own tenant scopes: one with nothing set for the sign-in lookup, one with only the user set for the account's
/// own row, and one with the new user and the new space for creating the account.
/// </summary>
public sealed class AccountService(
    UserManager<User> users,
    IPasswordHasher<User> hasher,
    AccountRepository accounts,
    SandboxRepository sandboxes,
    MemoryForgetRepository forgets,
    PolicyService policies,
    TenantScope scope,
    TenantContext tenant,
    IServiceScopeFactory scopes,
    RunScopes runScopes,
    MemoryFeed memoryFeed,
    ConnectorHub connectorHub,
    ToolCatalog catalog,
    IOptions<IdentityOptions> identity,
    TimeProvider time)
{
    #region Public Methods

    public async Task<bool> IsSetupOpen(CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var count = await accounts.CountUsers(cancellationToken);
        await work.Commit(cancellationToken);
        return count == 0;
    }

    /// <summary>
    /// Creates the owner, their personal space, and the owner membership in one transaction, and only while there
    /// are no users. Two requests take turns on a database lock, so setup works exactly once.
    /// </summary>
    public async Task<SetupResult> CreateFirstAccount(
        string email,
        string displayName,
        string password,
        CancellationToken cancellationToken)
    {
        var userId = Guid.CreateVersion7();
        var spaceId = Guid.CreateVersion7();
        tenant.Set(spaceId, userId);
        await using var work = await scope.Begin(cancellationToken);
        await accounts.LockFirstRun(cancellationToken);

        if (await accounts.CountUsers(cancellationToken) > 0)
        {
            return new SetupResult(SetupOutcome.Closed, Guid.Empty, []);
        }

        var result = await AddAccount(NewUser(userId, email, displayName), password, spaceId, cancellationToken);

        if (result.Status is SetupOutcome.Created)
        {
            await work.Commit(cancellationToken);
        }

        return result;
    }

    /// <summary>
    /// Creates an account for someone who registered themselves, with a personal space of their own, and records
    /// the version of the terms they accepted. The caller has already checked the deployment allows registration.
    /// </summary>
    public async Task<SetupResult> Register(
        string email,
        string displayName,
        string password,
        string? acceptedTermsVersion,
        CancellationToken cancellationToken)
    {
        if (await FindUserId(email, cancellationToken) is not null)
        {
            return new SetupResult(SetupOutcome.Invalid, Guid.Empty, ["That email cannot be used to register."]);
        }

        var userId = Guid.CreateVersion7();
        var spaceId = Guid.CreateVersion7();
        tenant.Set(spaceId, userId);
        await using var work = await scope.Begin(cancellationToken);
        var user = NewUser(userId, email, displayName);
        user.TermsVersion = acceptedTermsVersion;
        user.TermsAcceptedAt = acceptedTermsVersion is null ? null : DateTimeOffset.UtcNow;
        var result = await AddAccount(user, password, spaceId, cancellationToken);

        if (result.Status is SetupOutcome.Created)
        {
            await work.Commit(cancellationToken);
        }

        return result;
    }

    /// <summary>
    /// Checks an email and password, counting failures and locking the account as Identity is set to. Failures are
    /// counted in one of two buckets: from a browser that has signed in to this account before
    /// (<paramref name="marker"/> names this account at its current security stamp), or from anyone else. Each
    /// bucket locks on its own, so strangers cannot keep the owner's own browser out, and guessing stays bounded.
    /// </summary>
    public async Task<CredentialResult> CheckCredentials(
        string email,
        string password,
        BrowserMarker? marker,
        CancellationToken cancellationToken)
    {
        // An unknown email takes every step below against an account id nobody has, which row-level security shows
        // nothing, so how long a refusal takes, alone or with others in parallel, does not say which emails exist.
        var userId = await FindUserId(email, cancellationToken) ?? Guid.CreateVersion7();
        tenant.SetUser(userId);
        var user = await ReadAccount(userId, cancellationToken);
        var knownBrowser = user is not null && marker?.Names(user) is true;
        var lockout = identity.Value.Lockout;
        var now = time.GetUtcNow();
        var attempt = await InOwnTransaction(
            () => accounts.TakeSignInAttempt(userId, knownBrowser, now, cancellationToken),
            cancellationToken);

        // Hashed once, outside any transaction, so no lock is held while it runs. A guess is checked against the
        // real password only with an attempt the bucket allowed; otherwise against the decoy, which costs the same.
        var mayCheck = user?.PasswordHash is not null && attempt <= lockout.MaxFailedAccessAttempts;
        var verdict = hasher.VerifyHashedPassword(
            user ?? new User(),
            mayCheck ? user!.PasswordHash! : DecoyPassword.Hash,
            password);

        if (!mayCheck || verdict is PasswordVerificationResult.Failed)
        {
            await InOwnTransaction(
                () => accounts.RecordWrongPassword(
                    userId,
                    knownBrowser,
                    attempt ?? 0,
                    lockout.MaxFailedAccessAttempts,
                    time.GetUtcNow() + lockout.DefaultLockoutTimeSpan,
                    cancellationToken),
                cancellationToken);
            return CredentialResult.Refused;
        }

        var accepted = await InOwnTransaction(
            () => accounts.RecordRightPassword(userId, knownBrowser, time.GetUtcNow(), cancellationToken),
            cancellationToken);

        if (!accepted)
        {
            return CredentialResult.Refused;
        }

        if (verdict is PasswordVerificationResult.SuccessRehashNeeded)
        {
            await UpgradeHash(user!, password, cancellationToken);
        }

        return Accepted(user!);
    }

    /// <summary>The user's current security stamp, or null when the user no longer exists. Runs with only the user set.</summary>
    public async Task<string?> GetSecurityStamp(Guid userId, CancellationToken cancellationToken)
    {
        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        var user = await users.FindByIdAsync(userId.ToString());
        var stamp = user is null ? null : await users.GetSecurityStampAsync(user);
        await work.Commit(cancellationToken);
        return stamp;
    }

    /// <summary>
    /// Adds a person to the space, when <paramref name="actorUserId"/> is an owner or an admin of it. Null when they
    /// are not. When the space is personal and has one member, every live sandbox is retired in this same
    /// transaction, before the new membership is visible: the one person who could see a private write is no longer
    /// the only person who can reach the sandbox. The retirement holds the space's copy fence, so a copy still in
    /// flight re-checks the audience before it writes. The new person joins as themselves, because a user row is
    /// theirs to write. The password is random and is not returned, so this join does not sign anyone in.
    /// </summary>
    public async Task<Guid?> AddMember(Guid spaceId, Guid actorUserId, MembershipRole role, CancellationToken cancellationToken)
    {
        if (!await ActorMayAddAMember(spaceId, actorUserId, cancellationToken))
        {
            return null;
        }

        var memberId = Guid.CreateVersion7();
        var email = $"{memberId:N}@example.test";
        var member = new User
        {
            Id = memberId,
            UserName = $"user-{memberId:N}",
            NormalizedUserName = $"USER-{memberId:N}".ToUpperInvariant(),
            Email = email,
            NormalizedEmail = $"{memberId:N}@EXAMPLE.TEST".ToUpperInvariant(),
            DisplayName = "Another member",
        };
        member.PasswordHash = hasher.HashPassword(member, $"pw-{Convert.ToHexString(RandomNumberGenerator.GetBytes(18))}");
        tenant.Set(spaceId, memberId);
        await using var work = await scope.Begin(cancellationToken);

        // The membership insert also locks the space through its foreign key. Lock it before retiring sandboxes.
        await accounts.GetSpaceForUpdate(spaceId, cancellationToken);
        if (await accounts.IsPersonalWithOneMember(spaceId, cancellationToken))
        {
            await sandboxes.RetireLive(time.GetUtcNow(), cancellationToken);
        }

        accounts.Add(member);
        accounts.Add(new Membership { SpaceId = spaceId, UserId = memberId, Role = role });
        await work.Commit(cancellationToken);
        return memberId;
    }

    /// <summary>
    /// Removes <paramref name="memberUserId"/> from <paramref name="spaceId"/> when <paramref name="actorUserId"/> is
    /// allowed to do so and the space keeps at least one owner. Records a durable memory forget request in the same
    /// transaction whenever the deployment policy permits a memory service, then tells the active provider after the
    /// commit with no tenant transaction open.
    /// </summary>
    public async Task<bool> RemoveMember(
        Guid spaceId,
        Guid actorUserId,
        Guid memberUserId,
        CancellationToken cancellationToken)
    {
        MemoryForgetRequest? forget = null;
        EffectivePolicy? policy = null;
        tenant.Set(spaceId, actorUserId);

        await using (var work = await scope.Begin(cancellationToken))
        {
            await accounts.LockSpaceMemberships(spaceId, cancellationToken);
            var actorRole = await accounts.FindRole(spaceId, actorUserId, cancellationToken);
            var target = await accounts.FindMembershipForUpdate(spaceId, memberUserId, cancellationToken);

            if (actorRole is null || target is null)
            {
                return false;
            }

            var allowed = actorUserId == memberUserId
                || actorRole is MembershipRole.Owner
                || (actorRole is MembershipRole.Admin && target.Role is MembershipRole.Member);

            if (!allowed)
            {
                return false;
            }

            if (target.Role is MembershipRole.Owner && await accounts.CountOwners(spaceId, cancellationToken) <= 1)
            {
                return false;
            }

            accounts.Remove(target);

            if (memoryFeed.IsAllowed)
            {
                forget = new MemoryForgetRequest
                {
                    Kind = MemoryForgetKind.Person,
                    PersonId = memberUserId,
                    CreatedAt = time.GetUtcNow(),
                };
                forgets.Add(forget);
                policy = await policies.GetEffective(spaceId, cancellationToken);
            }

            await work.Commit(cancellationToken);
        }

        connectorHub.NotifyMemberRemoved(spaceId, memberUserId);

        if (forget is not null && memoryFeed.IsActive)
        {
            await memoryFeed.TryForget(runScopes, forget, policy!, cancellationToken);
        }

        return true;
    }

    /// <summary>
    /// Whether <paramref name="actorUserId"/> may add a member of <paramref name="spaceId"/>. The check uses its own
    /// scope, because the join that follows writes the new person's user row and the tenant context cannot change user.
    /// </summary>
    private async Task<bool> ActorMayAddAMember(Guid spaceId, Guid actorUserId, CancellationToken cancellationToken)
    {
        await using var actor = scopes.CreateAsyncScope();
        var services = actor.ServiceProvider;
        services.GetRequiredService<TenantContext>().Set(spaceId, actorUserId);
        await using var work = await services.GetRequiredService<TenantScope>().Begin(cancellationToken);
        var role = await services.GetRequiredService<AccountRepository>().FindRole(spaceId, actorUserId, cancellationToken);
        await work.Commit(cancellationToken);
        return role is MembershipRole.Owner or MembershipRole.Admin;
    }

    /// <summary>
    /// Makes a personal space shared. Every live sandbox is retired in this same transaction, before the kind
    /// changes: a private conversation in a shared space is not one person's any more. The retirement holds the
    /// space's copy fence, so a copy still in flight re-checks the audience before it writes. False when the caller
    /// may not change the space, or the space is not there. Already shared is left as it is.
    /// </summary>
    public async Task<bool> MakeShared(Guid spaceId, Guid userId, CancellationToken cancellationToken)
    {
        tenant.Set(spaceId, userId);
        await using var work = await scope.Begin(cancellationToken);
        var role = await accounts.FindRole(spaceId, userId, cancellationToken);

        if (role is not (MembershipRole.Owner or MembershipRole.Admin))
        {
            return false;
        }

        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is { Kind: SpaceKind.Personal })
        {
            await sandboxes.RetireLive(time.GetUtcNow(), cancellationToken);
            await accounts.MakeShared(spaceId, cancellationToken);
        }

        await work.Commit(cancellationToken);
        return true;
    }

    /// <summary>The spaces the signed-in person can pick from. The user comes from the tenant context.</summary>
    public async Task<IReadOnlyList<SpaceMembership>> ListSpaces(Guid userId, CancellationToken cancellationToken)
    {
        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        var memberships = await accounts.ListMemberships(cancellationToken);
        await work.Commit(cancellationToken);
        return memberships;
    }

    /// <summary>
    /// The person's role in the space, or null when they are not a member. Only the user is set while it runs, so
    /// no space data is read before the answer.
    /// </summary>
    public async Task<MembershipRole?> FindRole(Guid spaceId, Guid userId, CancellationToken cancellationToken)
    {
        tenant.SetUser(userId);
        await using var work = await scope.Begin(cancellationToken);
        var role = await accounts.FindRole(spaceId, userId, cancellationToken);
        await work.Commit(cancellationToken);
        return role;
    }

    #endregion

    #region Private Methods

    private async Task<SetupResult> AddAccount(User user, string password, Guid spaceId, CancellationToken cancellationToken)
    {
        var created = await users.CreateAsync(user, password);

        if (!created.Succeeded)
        {
            return new SetupResult(SetupOutcome.Invalid, Guid.Empty, [.. created.Errors.Select(error => error.Description)]);
        }

        accounts.Add(PersonalSpace(spaceId, user.DisplayName));
        accounts.Add(new Membership { SpaceId = spaceId, UserId = user.Id, Role = MembershipRole.Owner });

        // A space starts with the built-in tools as rows, so its first bot's editor already lists them.
        await catalog.EnsureBuiltins(cancellationToken);
        return new SetupResult(SetupOutcome.Created, user.Id, [], await users.GetSecurityStampAsync(user));
    }

    private async Task<Guid?> FindUserId(string email, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var userId = await accounts.FindUserIdForSignIn(email, cancellationToken);
        await work.Commit(cancellationToken);
        return userId;
    }

    private async Task<User?> ReadAccount(Guid userId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var user = await users.FindByIdAsync(userId.ToString());
        await work.Commit(cancellationToken);
        return user;
    }

    /// <summary>Runs one statement in a transaction of its own, so any row lock it takes ends with it.</summary>
    private async Task<T> InOwnTransaction<T>(Func<Task<T>> statement, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var result = await statement();
        await work.Commit(cancellationToken);
        return result;
    }

    private async Task InOwnTransaction(Func<Task> statement, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        await statement();
        await work.Commit(cancellationToken);
    }

    /// <summary>Stores the right password in the current format: hashed outside any transaction, then one write.</summary>
    private async Task UpgradeHash(User user, string password, CancellationToken cancellationToken)
    {
        var upgraded = hasher.HashPassword(user, password);
        await InOwnTransaction(
            () => accounts.UpgradePasswordHash(user.Id, user.PasswordHash!, upgraded, cancellationToken),
            cancellationToken);
    }

    private static CredentialResult Accepted(User user) =>
        new(true, user.Id, user.Email ?? string.Empty, user.DisplayName, user.SecurityStamp ?? string.Empty);

    private static User NewUser(Guid userId, string email, string displayName) => new()
    {
        Id = userId,
        UserName = email,
        Email = email,
        DisplayName = displayName,
    };

    private static Space PersonalSpace(Guid spaceId, string displayName) => new()
    {
        Id = spaceId,
        Kind = SpaceKind.Personal,
        Name = displayName,
        Slug = $"personal-{spaceId:N}",
    };

    #endregion
}
