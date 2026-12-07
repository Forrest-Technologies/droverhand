namespace Drover.Domain.Git;

/// <summary>
/// Builds the environment that lets git in a sandbox use a bot's credentials for one command, through git's own
/// <c>GIT_CONFIG_COUNT</c> settings and a credential helper. Nothing is written to the sandbox's files: the values
/// live in that one process's environment and end with it.
/// </summary>
/// <remarks>
/// The helper picks a credential by the request's host and the first part of its path, the owner, so two accounts on
/// one host stay apart. Hosts and owners come from <see cref="GitRules"/>-checked names, which hold no character a
/// shell gives meaning to; the secret values are read from variables, never written into the helper's text.
/// </remarks>
public static class GitCommandEnvironment
{
    #region Private Fields

    public const string UserVariablePrefix = "DROVER_GIT_USER_";

    public const string TokenVariablePrefix = "DROVER_GIT_TOKEN_";

    #endregion

    #region Public Methods

    public static IReadOnlyDictionary<string, string> Build(IReadOnlyList<GitCommandCredential> credentials)
    {
        if (credentials.Count == 0)
        {
            return new Dictionary<string, string>();
        }

        foreach (var credential in credentials)
        {
            EnsureSafe(credential);
        }

        var environment = new Dictionary<string, string>(StringComparer.Ordinal) { ["GIT_TERMINAL_PROMPT"] = "0" };
        var settings = new List<(string Key, string Value)>();
        var helper = Helper(credentials);

        foreach (var host in credentials.Select(credential => credential.Host).Distinct(StringComparer.Ordinal))
        {
            // An empty helper first clears any helper the sandbox already has for this host, so ours is the only one.
            settings.Add(($"credential.https://{host}.helper", string.Empty));
            settings.Add(($"credential.https://{host}.helper", helper));
            settings.Add(($"credential.https://{host}.useHttpPath", "true"));
        }

        environment["GIT_CONFIG_COUNT"] = settings.Count.ToString(CultureInfo.InvariantCulture);

        for (var index = 0; index < settings.Count; index++)
        {
            environment[$"GIT_CONFIG_KEY_{index}"] = settings[index].Key;
            environment[$"GIT_CONFIG_VALUE_{index}"] = settings[index].Value;
        }

        for (var index = 0; index < credentials.Count; index++)
        {
            environment[$"{UserVariablePrefix}{index + 1}"] = credentials[index].Credential.Username;
            environment[$"{TokenVariablePrefix}{index + 1}"] = credentials[index].Credential.Password;
        }

        return environment;
    }

    #endregion

    #region Private Methods

    private static string Helper(IReadOnlyList<GitCommandCredential> credentials)
    {
        var choices = string.Join(
            ' ',
            credentials.Select((credential, index) =>
                $"{credential.Host}/{credential.Owner}) printf 'username=%s\\npassword=%s\\n' \"${UserVariablePrefix}{index + 1}\" \"${TokenVariablePrefix}{index + 1}\";;"));

        return string.Join(
            ' ',
            "!f() { test \"$1\" = get || return 0; h=; p=;",
            "while IFS= read -r l && [ -n \"$l\" ]; do case \"$l\" in host=*) h=\"${l#host=}\";; path=*) p=\"${l#path=}\";; esac; done;",
            "o=$(printf '%s' \"${p%%/*}\" | tr '[:upper:]' '[:lower:]');",
            $"case \"$h/$o\" in {choices} esac; }}; f");
    }

    private static void EnsureSafe(GitCommandCredential credential)
    {
        if (!GitRules.IsHost(credential.Host) || !GitRules.IsLogin(credential.Owner))
        {
            throw new ArgumentException("A git host or owner name is not one the credential helper may hold.", nameof(credential));
        }
    }

    #endregion
}
