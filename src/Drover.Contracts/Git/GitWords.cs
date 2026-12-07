namespace Drover.Contracts.Git;

/// <summary>Sentences the server and the screens both say about git accounts, kept in one place so they cannot drift.</summary>
public static class GitWords
{
    /// <summary>Told to a person who tries to change or disconnect a token that is private to someone else.</summary>
    public const string NotYours = "That token is private to the person who connected it, so only they can change or disconnect it.";
}
