namespace Drover.Engine.Sandboxes;

/// <summary>
/// Settings for a person's own actions on a bot's sandbox, bound from <c>Drover:Sandbox</c>. A value below one
/// second is refused at server start; there is no upper bound.
/// </summary>
public sealed class SandboxControlOptions
{
    #region Constants

    public const string Section = "Drover:Sandbox";

    public const int DefaultPersonCommandSeconds = 300;

    #endregion

    #region Properties

    /// <summary>
    /// How many seconds a person's command in a bot's sandbox may run before it is stopped. The request waits for
    /// the command, so this is also how long the person's request may hold. Defaults to five minutes; there is no
    /// ceiling, the operator decides.
    /// </summary>
    public int PersonCommandSeconds { get; set; } = DefaultPersonCommandSeconds;

    #endregion
}

/// <summary>
/// Refuses a <c>Drover:Sandbox:PersonCommandSeconds</c> below one second, naming the setting. Runs at server start.
/// </summary>
public sealed class SandboxControlOptionsValidator : IValidateOptions<SandboxControlOptions>
{
    #region Interface Implementations

    public ValidateOptionsResult Validate(string? name, SandboxControlOptions options) =>
        options.PersonCommandSeconds < 1
            ? ValidateOptionsResult.Fail(
                $"Drover:Sandbox:PersonCommandSeconds is {options.PersonCommandSeconds}. It must be at least 1 second; there is no upper limit.")
            : ValidateOptionsResult.Success;

    #endregion
}
