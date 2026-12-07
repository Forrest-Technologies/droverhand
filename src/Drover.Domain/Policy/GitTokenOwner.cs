namespace Drover.Domain.Policy;

/// <summary>Whose a personal access token for a git host is. Ordered from strictest to loosest.</summary>
public enum GitTokenOwner
{
    /// <summary>Each token is private to the person who pasted it, and only that person's runs use it.</summary>
    Person,

    /// <summary>A token belongs to the space: any bot given its account uses it, in anyone's run.</summary>
    Space,
}
