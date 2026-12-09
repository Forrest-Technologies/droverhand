namespace Drover.Adapters.Anthropic;

/// <summary>
/// Signs a person in with their own Claude plan through the Claude runner, which runs the provider's own command line
/// tool, unmodified, in a profile of its own for that person. The tool makes the sign-in address and keeps the
/// person's credentials in the runner; the person pastes the code the provider shows them, which goes to the tool once
/// and is kept nowhere. The token set DroverHand keeps holds only the profile's random id, never a Claude credential.
/// Signing out signs the tool out and removes the profile. A token set from before the runner (one without a profile)
/// is over: renewing it ends it, so the person is asked to sign in again (docs/adr/0040).
/// </summary>
public sealed class ClaudeCodeSignIn(IHttpClientFactory httpClients, IOptionsMonitor<ClaudeRunnerOptions> options, ILogger<ClaudeCodeSignIn> logger) : IModelSignIn
{
    #region Private Fields

    public const string ConnectionKind = "anthropic_signin";

    /// <summary>The key of the profile id in the token set's details.</summary>
    public const string ProfileDetail = "profile";

    /// <summary>The provider's codes are far shorter; this only bounds what is sent.</summary>
    public const int LongestCode = 2048;

    private const string PasteAgain = "That does not look like the whole code. Copy all of it, including the # in the middle, and paste it again.";

    private const string StartAgain = "Claude did not accept that code. Start the sign-in again to get a new one.";

    private const string Busy = "Too many Claude sign-ins are waiting on this server. Try again in a few minutes.";

    private const string Installing = "Claude Code is being installed on this server for its first Claude sign-in. Try again in a minute or two.";

    private const string InstallFailed = "Claude Code could not be installed on this server. The Claude runner's log says why. Try again in a minute.";

    #endregion

    #region Properties

    public string Kind => ConnectionKind;

    public string DisplayName => "Claude plan";

    public bool IsPersonalPlan => true;

    #endregion

    #region Public Methods

    /// <summary>The profile a token set names, or null for one that names none (a token set from before the runner).</summary>
    public static string? ProfileOf(ModelTokens tokens) =>
        tokens.Details.TryGetValue(ProfileDetail, out var profile) && ClaudeRunner.IsProfile(profile) && tokens.AccessToken == profile
            ? profile
            : null;

    #endregion

    #region Interface Implementations

    /// <summary>
    /// Any device: the tool makes its own sign-in address, which always shows the code to paste, so a device that
    /// listens for a return is sent to the same page and its listener is not used.
    /// </summary>
    public bool AcceptsRedirect(Uri? redirectUri) =>
        redirectUri is null || (redirectUri.IsAbsoluteUri && redirectUri.IsLoopback && redirectUri.Scheme == Uri.UriSchemeHttp);

    public async Task<ModelSignInStep> Begin(ModelSignInAttempt attempt, CancellationToken cancellation)
    {
        var runner = Runner();

        if (!runner.IsConfigured)
        {
            throw new ModelSignInRefusedException(ClaudeRunner.Missing);
        }

        // The same person's sign-in that was still waiting is over: its profile in the runner goes with it.
        if (attempt.Replaced.TryGetValue(ProfileDetail, out var replaced) && ClaudeRunner.IsProfile(replaced))
        {
            await RemoveIfYouCan(runner, replaced, cancellation);
        }

        using var response = await Ask(() => runner.Send(HttpMethod.Post, "/v1/sign-ins", null, false, cancellation));
        var answer = await ClaudeRunner.ReadObject(response, cancellation);

        if (response.StatusCode == HttpStatusCode.ServiceUnavailable)
        {
            throw new ModelSignInRefusedException(Text(answer?["state"]) switch
            {
                "installing" => Installing,
                "install_failed" => InstallFailed,
                _ => Busy,
            });
        }

        answer = response.IsSuccessStatusCode ? answer : null;
        var profile = Text(answer?["profile"]);
        var address = Text(answer?["address"]);

        if (!ClaudeRunner.IsProfile(profile)
            || !Uri.TryCreate(address, UriKind.Absolute, out var page)
            || page.Scheme != Uri.UriSchemeHttps)
        {
            throw new ModelSignInRefusedException("The Claude runner could not start a sign-in. Try again, and check the runner's log if it keeps failing.");
        }

        return new ModelSignInStep(page, null, ModelSignInWait.Paste)
        {
            Kept = new Dictionary<string, string>(StringComparer.Ordinal) { [ProfileDetail] = profile! },
        };
    }

    public async Task<ModelTokens?> Finish(ModelSignInAttempt attempt, ModelSignInReturn arrived, CancellationToken cancellation)
    {
        if (!attempt.Begun.TryGetValue(ProfileDetail, out var profile) || !ClaudeRunner.IsProfile(profile))
        {
            throw new ModelSignInRefusedException(StartAgain);
        }

        var code = arrived.Text.Trim();

        if (code.Length is 0 or > LongestCode || code.Any(char.IsWhiteSpace) || !code.Contains('#', StringComparison.Ordinal))
        {
            throw new ModelSignInRefusedException(PasteAgain);
        }

        var runner = Runner();
        var body = new JsonObject { ["code"] = code };
        using var response = await Ask(() => runner.Send(HttpMethod.Post, $"/v1/sign-ins/{profile}/code", body, false, cancellation));

        switch (response.StatusCode)
        {
            case HttpStatusCode.OK:
                break;
            case HttpStatusCode.BadRequest:
                throw new ModelSignInRefusedException(PasteAgain);
            case HttpStatusCode.UnprocessableEntity or HttpStatusCode.NotFound:
                // The runner ended its side: the code was refused or the sign-in ran out. Another paste could only fail.
                throw new ModelSignInRefusedException(StartAgain) { EndsAttempt = true };
            default:
                throw new ModelSignInRefusedException(ClaudeRunner.NotReached);
        }

        // The person is signed in now. Removing the profile of their earlier sign-in is a courtesy that may fail.
        if (attempt.Earlier.TryGetValue(ProfileDetail, out var earlier) && ClaudeRunner.IsProfile(earlier) && earlier != profile)
        {
            await RemoveIfYouCan(runner, earlier, cancellation);
        }

        return new ModelTokens
        {
            AccessToken = profile,
            Details = new Dictionary<string, string>(StringComparer.Ordinal) { [ProfileDetail] = profile },
        };
    }

    /// <summary>
    /// Nothing to renew: the tool keeps its own sign-in fresh in the runner. A token set that names no profile, one
    /// kept before the runner existed, has ended, and the person is asked to sign in again.
    /// </summary>
    public Task<ModelTokens> Refresh(ModelTokens current, CancellationToken cancellation) =>
        ProfileOf(current) is null ? Task.FromException<ModelTokens>(new SignInEndedException()) : Task.FromResult(current);

    /// <summary>Signs the tool out and removes the profile. A token set that names no profile has nothing in the runner.</summary>
    public async Task Revoke(ModelTokens current, CancellationToken cancellation)
    {
        var runner = Runner();

        if (ProfileOf(current) is { } profile && runner.IsConfigured)
        {
            await Remove(runner, profile, cancellation);
        }
    }

    #endregion

    #region Private Methods

    private ClaudeRunner Runner() => new(httpClients, options.CurrentValue);

    /// <summary>Signs a profile out and removes it. One that is already gone is fine.</summary>
    private static async Task Remove(ClaudeRunner runner, string profile, CancellationToken cancellation)
    {
        using var response = await runner.Send(HttpMethod.Delete, $"/v1/profiles/{profile}", null, false, cancellation);

        if (!response.IsSuccessStatusCode && response.StatusCode != HttpStatusCode.NotFound)
        {
            throw new ModelProviderException(ModelFailure.Unreachable, "The Claude runner could not remove the sign-in. Try signing out again.");
        }
    }

    /// <summary>Removes a profile when the runner can be asked; one it cannot remove now stays in the runner.</summary>
    private async Task RemoveIfYouCan(ClaudeRunner runner, string profile, CancellationToken cancellation)
    {
        try
        {
            await Remove(runner, profile, cancellation);
        }
        catch (ModelProviderException unreached)
        {
            // Only the kind of failure: no profile id is logged.
            logger.LogInformation("A profile in the Claude runner could not be removed now: {Failure}", unreached.Failure);
        }
    }

    /// <summary>A runner that is not set up or cannot be reached is a refused sign-in, in the runner's words.</summary>
    private static async Task<HttpResponseMessage> Ask(Func<Task<HttpResponseMessage>> send)
    {
        try
        {
            return await send();
        }
        catch (ModelProviderException failure) when (failure.Failure is ModelFailure.Unreachable)
        {
            throw new ModelSignInRefusedException(failure.Message);
        }
    }

    private static string? Text(JsonNode? node) => node?.GetValueKind() == JsonValueKind.String ? node.GetValue<string>() : null;

    #endregion
}
