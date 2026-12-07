namespace Drover.Domain.Git;

/// <summary>What a bot may do in the repositories it is given.</summary>
public enum GitAccessLevel
{
    /// <summary>Clone and fetch.</summary>
    Read,

    /// <summary>Clone, fetch, push branches, and open pull requests.</summary>
    Write,
}
