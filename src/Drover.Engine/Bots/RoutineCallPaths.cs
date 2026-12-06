namespace Drover.Engine.Bots;

/// <summary>Where a call routine is called on this server: its address is this prefix and its key.</summary>
public static class RoutineCallPaths
{
    #region Constants

    public const string Prefix = "/api/calls/";

    /// <summary>The header that carries a call routine's secret.</summary>
    public const string SecretHeader = "X-Drover-Secret";

    #endregion
}
