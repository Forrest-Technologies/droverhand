namespace Drover.Domain.Policy;

/// <summary>
/// One named rule of <see cref="DeploymentPolicy"/>: how to read its value, how loose that value is, and where it
/// is enforced. A higher looseness is a less strict value. A locked rule cannot be loosened below its preset, save
/// for a <see cref="SelfHostedMayLoosen"/> rule, which the self-hosted preset lets its operator loosen.
/// </summary>
public sealed record PolicyRule(
    string Name,
    Func<DeploymentPolicy, object> Read,
    Func<DeploymentPolicy, int> Looseness,
    Enforcement Enforcement,
    bool IsLocked = true,
    Func<DeploymentPolicy, bool>? IsDefined = null)
{
    #region Constants

    /// <summary>How a limit reads when it is the largest number, which stands for none.</summary>
    public const string NoLimit = "No limit";

    /// <summary>How a list of names reads when it is empty.</summary>
    public const string NoNames = "None";

    #endregion

    #region Properties

    /// <summary>
    /// A permission the hosted preset leaves on by the owner's decision, because what it could cost a shared server
    /// is bounded by other rules. Every other locked rule is at its strictest in the hosted preset, so a rule left
    /// loose there by accident is still caught. An operator may still turn such a rule off.
    /// </summary>
    public bool IsAllowedWhenHosted { get; init; }

    /// <summary>A numeric limit or floor: how much of something is allowed, as opposed to whether it is.</summary>
    public bool IsLimit { get; init; }

    /// <summary>
    /// A locked rule the self-hosted preset lets its operator loosen past the preset, because the bound on what it
    /// can cost is the operator's judgment about who may save such a rule, not a number the preset can hold. The
    /// hosted preset keeps the rule locked.
    /// </summary>
    public bool SelfHostedMayLoosen { get; init; }

    #endregion

    #region Public Methods

    /// <summary>A rule that allows something when true.</summary>
    public static PolicyRule Permission(
        string name,
        Func<DeploymentPolicy, bool> read,
        Enforcement enforcement,
        bool isLocked = true,
        bool allowedWhenHosted = false,
        bool selfHostedMayLoosen = false) =>
        new(name, policy => read(policy), policy => read(policy) ? 1 : 0, enforcement, isLocked)
        {
            IsAllowedWhenHosted = allowedWhenHosted,
            SelfHostedMayLoosen = selfHostedMayLoosen,
        };

    /// <summary>A rule that demands something when true.</summary>
    public static PolicyRule Requirement(
        string name,
        Func<DeploymentPolicy, bool> read,
        Enforcement enforcement,
        bool isLocked = true) =>
        new(name, policy => read(policy), policy => read(policy) ? 0 : 1, enforcement, isLocked);

    /// <summary>A rule with several values, declared from strictest to loosest.</summary>
    public static PolicyRule Choice<TValue>(
        string name,
        Func<DeploymentPolicy, TValue> read,
        Enforcement enforcement,
        bool isLocked = true)
        where TValue : struct, Enum =>
        new(
            name,
            policy => read(policy),
            policy => Convert.ToInt32(read(policy)),
            enforcement,
            isLocked,
            policy => Enum.IsDefined(read(policy)));

    /// <summary>
    /// A list of names the operator sets. It never loosens anything by itself, so it counts as the same looseness
    /// whatever it holds: the rule that decides whether the list is read is the one that is locked and compared,
    /// and an empty list offers nothing.
    /// </summary>
    public static PolicyRule Names(
        string name,
        Func<DeploymentPolicy, IReadOnlyList<string>> read,
        Enforcement enforcement) =>
        new(name, policy => read(policy), _ => 0, enforcement);

    /// <summary>
    /// A numeric limit. A higher value is looser; <paramref name="strictest"/> is the value the hosted preset sets,
    /// so it counts as looseness zero. A limit of zero or less is not a value the rule has.
    /// </summary>
    public static PolicyRule Limit(
        string name,
        Func<DeploymentPolicy, int> read,
        int strictest,
        Enforcement enforcement,
        bool isLocked = true) =>
        new(name, policy => read(policy), policy => read(policy) - strictest, enforcement, isLocked, policy => read(policy) > 0) { IsLimit = true };

    /// <summary>
    /// A numeric floor. A lower value is looser; <paramref name="strictest"/> is the value the hosted preset sets, so it
    /// counts as looseness zero. A floor of zero or less is not a value the rule has.
    /// </summary>
    public static PolicyRule Floor(
        string name,
        Func<DeploymentPolicy, int> read,
        int strictest,
        Enforcement enforcement,
        bool isLocked = true) =>
        new(name, policy => read(policy), policy => strictest - read(policy), enforcement, isLocked, policy => read(policy) > 0) { IsLimit = true };

    /// <summary>
    /// False for a choice whose value is not one of the declared members, which configuration binding accepts for
    /// a number such as -1. Such a value is never read as stricter than the preset.
    /// </summary>
    public bool HasDefinedValue(DeploymentPolicy policy) => IsDefined?.Invoke(policy) ?? true;

    public string ReadText(DeploymentPolicy policy) =>
        Read(policy) switch
        {
            true => "true",
            false => "false",
            int.MaxValue when IsLimit => NoLimit,
            IReadOnlyList<string> { Count: 0 } => NoNames,
            IReadOnlyList<string> names => string.Join(", ", names),
            var value => value.ToString() ?? string.Empty,
        };

    #endregion
}
