namespace Drover.Domain.Git;

/// <summary>Why a git host could not answer.</summary>
public enum GitHostFailure
{
    /// <summary>The operator has not set this host up on the server.</summary>
    NotSetUp,

    /// <summary>The host is down, busy, slow, or could not be reached. Trying later may work.</summary>
    Unavailable,

    /// <summary>The host refused: the account is gone, the server's access to it was removed, or a repository is not reachable.</summary>
    Refused,

    /// <summary>The answer was not the shape the adapter reads.</summary>
    Malformed,
}
