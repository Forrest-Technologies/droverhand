
namespace Drover.Data.Tenancy;

/// <summary>Reads what a failed transaction means, so callers outside this project need no driver types.</summary>
public static class TenantErrors
{
    #region Public Methods

    /// <summary>True when a unique index refused the write, such as one waiting suggestion per conversation.</summary>
    public static bool IsUniqueViolation(Exception exception) =>
        exception is DbUpdateException { InnerException: PostgresException { SqlState: PostgresErrorCodes.UniqueViolation } };

    #endregion
}
