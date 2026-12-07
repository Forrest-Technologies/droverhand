namespace Drover.Engine.Git;

/// <summary>How git values are written on the wire: lowercase words, as the contracts describe them.</summary>
public static class GitViews
{
    #region Public Methods

    public static string ToWireName(this GitAccessLevel access) => access is GitAccessLevel.Write ? "write" : "read";

    public static string ToWireName(this GitAccountKind kind) => kind is GitAccountKind.Organization ? "organization" : "user";

    public static string ToWireName(this GitSignInState state) => state switch
    {
        GitSignInState.Done => "done",
        GitSignInState.Refused => "refused",
        GitSignInState.Expired => "expired",
        _ => "waiting",
    };

    #endregion
}
