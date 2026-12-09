namespace Drover.Server.Sandboxes;

/// <summary>
/// Tokens for the egress proxy, made from the server's data protection key ring: the sandbox's id, protected, as
/// URL-safe text. No token is stored, and every one still verifies after a restart for as long as its key does.
/// </summary>
public sealed class EgressTokens(IDataProtectionProvider protection) : IEgressTokens
{
    #region Private Fields

    private readonly IDataProtector protector = protection.CreateProtector("Drover.Sandbox.EgressToken.v1");

    #endregion

    #region Interface Implementations

    public string Issue(Guid sandboxId) =>
        System.Buffers.Text.Base64Url.EncodeToString(protector.Protect(Encoding.UTF8.GetBytes(sandboxId.ToString("D"))));

    public bool Verify(Guid sandboxId, string token)
    {
        if (token.Length is 0 or > 1024 || !System.Buffers.Text.Base64Url.IsValid(token))
        {
            return false;
        }

        try
        {
            var plain = protector.Unprotect(System.Buffers.Text.Base64Url.DecodeFromChars(token));

            return CryptographicOperations.FixedTimeEquals(plain, Encoding.UTF8.GetBytes(sandboxId.ToString("D")));
        }
#pragma warning disable DRV0005
        catch (CryptographicException)
        {
            return false;
        }
#pragma warning restore DRV0005
    }

    #endregion
}
