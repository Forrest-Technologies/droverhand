namespace Drover.Domain.Git;

/// <summary>Where a device sign-in stands at the host.</summary>
public enum GitSignInState
{
    /// <summary>The person has not approved yet.</summary>
    Waiting,

    /// <summary>The host asks to be asked less often.</summary>
    SlowDown,

    /// <summary>The person declined, or the host refused the sign-in.</summary>
    Refused,

    /// <summary>The code ran out before the person approved.</summary>
    Expired,

    /// <summary>The person approved; the accounts they may connect are known.</summary>
    Done,
}
