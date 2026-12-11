namespace Drover.Companion;

/// <summary>
/// Keeps the connector's credential in a file in the companion's own storage, encrypted with a key that Android's
/// keystore holds and never gives out. A file that cannot be read with that key is as good as none: the phone is then
/// not paired, and pairs again.
/// </summary>
public sealed class KeystoreTokenStore(string file, ILogger logger) : IConnectorTokenStore
{
    #region Constants

    private const string Keystore = "AndroidKeyStore";

    private const string KeyAlias = "drover.companion.connector";

    private const string Transformation = "AES/GCM/NoPadding";

    private const int TagBits = 128;

    private const int KeyBits = 256;

    private static readonly JsonSerializerOptions json = JsonSerializerOptions.Web;

    #endregion

    #region Interface Implementations

    public async Task<ConnectorCredential?> Load(CancellationToken cancellationToken)
    {
        if (!File.Exists(file))
        {
            return null;
        }

        try
        {
            var kept = await File.ReadAllBytesAsync(file, cancellationToken);
            var nonceLength = kept[0];
            using var cipher = Javax.Crypto.Cipher.GetInstance(Transformation)!;
            using var parameters = new Javax.Crypto.Spec.GCMParameterSpec(TagBits, kept, 1, nonceLength);
            cipher.Init(Javax.Crypto.CipherMode.DecryptMode, Key(), parameters);
            var plain = cipher.DoFinal(kept, 1 + nonceLength, kept.Length - 1 - nonceLength)!;
            return JsonSerializer.Deserialize<ConnectorCredential>(plain, json);
        }
        catch (Exception unreadable) when (unreadable is Java.Lang.Exception or JsonException or IOException or IndexOutOfRangeException)
        {
            logger.LogWarning(unreadable, "The kept pairing could not be read, so this phone is not paired.");
            return null;
        }
    }

    public async Task Save(ConnectorCredential credential, CancellationToken cancellationToken)
    {
        using var cipher = Javax.Crypto.Cipher.GetInstance(Transformation)!;
        cipher.Init(Javax.Crypto.CipherMode.EncryptMode, Key());
        var nonce = cipher.GetIV()!;
        var sealedBytes = cipher.DoFinal(JsonSerializer.SerializeToUtf8Bytes(credential, json))!;

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(file))!);
        var temporary = $"{file}.new";
        await File.WriteAllBytesAsync(temporary, [(byte)nonce.Length, .. nonce, .. sealedBytes], cancellationToken);
        File.Move(temporary, file, overwrite: true);
    }

    public Task Delete(CancellationToken cancellationToken)
    {
        File.Delete(file);
        return Task.CompletedTask;
    }

    #endregion

    #region The Key

    /// <summary>The companion's one key, made in the keystore the first time it is needed. It cannot be exported.</summary>
    private static Java.Security.IKey Key()
    {
        var store = Java.Security.KeyStore.GetInstance(Keystore)!;
        store.Load(null);

        if (store.GetKey(KeyAlias, null) is { } kept)
        {
            return kept;
        }

        var generator = Javax.Crypto.KeyGenerator.GetInstance(Android.Security.Keystore.KeyProperties.KeyAlgorithmAes, Keystore)!;
        using var spec = new Android.Security.Keystore.KeyGenParameterSpec.Builder(
                KeyAlias,
                Android.Security.Keystore.KeyStorePurpose.Encrypt | Android.Security.Keystore.KeyStorePurpose.Decrypt)
            .SetBlockModes(Android.Security.Keystore.KeyProperties.BlockModeGcm)
            .SetEncryptionPaddings(Android.Security.Keystore.KeyProperties.EncryptionPaddingNone)
            .SetKeySize(KeyBits)
            .Build();
        generator.Init(spec);
        return generator.GenerateKey()!;
    }

    #endregion
}


/// <summary>
/// Holds a pairing in memory between the server's answer and the person's "Pair". Nothing is kept on the phone until
/// they say so, and "Don't pair" removes the phone from the server with what is held here.
/// </summary>
public sealed class PendingTokenStore : IConnectorTokenStore
{
    #region Private Fields

    private ConnectorCredential? held;

    #endregion

    #region Interface Implementations

    public Task<ConnectorCredential?> Load(CancellationToken cancellationToken) => Task.FromResult(held);

    public Task Save(ConnectorCredential credential, CancellationToken cancellationToken)
    {
        held = credential;
        return Task.CompletedTask;
    }

    public Task Delete(CancellationToken cancellationToken)
    {
        held = null;
        return Task.CompletedTask;
    }

    #endregion
}
