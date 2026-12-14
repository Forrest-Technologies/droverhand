namespace Drover.Adapters.Anthropic;

/// <summary>
/// Where the Claude runner is, under <c>Drover:Models:ClaudeRunner</c>. The runner is a separate service that runs the
/// provider's own command line tool, unmodified, for each person who signs in with their Claude plan
/// (docs/adr/0040-claude-plan-through-the-official-cli.md). With no address the Claude plan cannot be used, and says so.
/// </summary>
public sealed class ClaudeRunnerOptions
{
    #region Private Fields

    public const string Section = "Drover:Models:ClaudeRunner";

    public const string AddressSetting = $"{Section}:Address";

    /// <summary>The models offered when the operator lists none and the runner cannot list the plan's own: the tool's names for the newest of each family.</summary>
    public static IReadOnlyList<string> DefaultModels { get; } = ["sonnet", "opus", "haiku"];

    #endregion

    #region Properties

    /// <summary>The runner's address on the server's private network, for example <c>http://claude-runner:8080</c>.</summary>
    public Uri? Address { get; set; }

    /// <summary>The secret the runner was started with. <see cref="SecretFile"/> is read when this is empty.</summary>
    public string? Secret { get; set; }

    public string? SecretFile { get; set; }

    /// <summary>
    /// The model names a Claude plan connection offers, as the tool takes them. Empty means the models each person's
    /// plan offers, as the tool lists them in the runner.
    /// </summary>
    public List<string> Models { get; set; } = [];

    #endregion

    #region Public Methods

    /// <summary>The shared secret, or null when neither setting holds one.</summary>
    public string? ReadSecret()
    {
        if (!string.IsNullOrWhiteSpace(Secret))
        {
            return Secret.Trim();
        }

        return !string.IsNullOrWhiteSpace(SecretFile) && File.Exists(SecretFile) ? File.ReadAllText(SecretFile).Trim() : null;
    }

    #endregion
}
