namespace Drover.Server.Tests;

/// <summary>
/// The server's Web Push key pair on disk: made once, the same for every server process that starts at once, and
/// never made again behind the operator's back when the stored one cannot be read. Each test has its own folder.
/// </summary>
public sealed class PushKeyStoreTests : IDisposable
{
    #region Private Fields

    private const string Subject = "https://drover.example.test";

    private readonly string keyRing = Path.Combine(Path.GetTempPath(), $"drover-push-keys-{Guid.NewGuid():N}");

    #endregion

    #region Public Methods

    [Fact]
    public async Task Servers_starting_at_once_all_end_up_with_the_one_pair_that_was_stored()
    {
        for (var round = 0; round < 20; round++)
        {
            var folder = Path.Combine(keyRing, $"round-{round}");
            Directory.CreateDirectory(folder);
            var protection = Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(folder, "ring")));

            var opened = await Task.WhenAll(Enumerable.Range(0, 8).Select(_ => Task.Run(() => Store(folder, protection).Open(Subject))));

            opened.Select(availability => availability.PublicKey).Distinct().Should().ContainSingle().Which.Should().NotBeNull(
                "every server must turn push on, but these were off: {0}",
                string.Join(" | ", opened.Select(availability => availability.Problem).OfType<string>().Distinct()));
            Directory.GetFiles(folder).Select(Path.GetFileName).Should().Equal(PushKeyStore.FileName);
            Store(folder, protection).Open(Subject).PublicKey.Should().Be(opened[0].PublicKey, "a later start reads the same pair");
        }
    }

    [Fact]
    public void A_server_that_lost_the_insert_race_uses_the_stored_pair()
    {
        Directory.CreateDirectory(keyRing);
        var real = Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(keyRing, "ring")));
        PushAvailability? stored = null;
        var racing = new RacingProtection(real, () => stored = Store(real).Open(Subject));

        var lost = new PushKeyStore(keyRing, racing, NullLogger<PushKeyStore>.Instance).Open(Subject);

        stored!.PublicKey.Should().NotBeNull();
        lost.PublicKey.Should().Be(stored.PublicKey, "the server that lost the insert reads the pair that won it");
        Directory.GetFiles(keyRing).Select(Path.GetFileName).Should().Equal(PushKeyStore.FileName);
    }

    [Fact]
    public void A_pair_the_key_ring_cannot_read_turns_push_off_with_the_fix_and_is_never_replaced()
    {
        Directory.CreateDirectory(keyRing);
        var made = Store(Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(keyRing, "first-ring")))).Open(Subject);
        var file = Path.Combine(keyRing, PushKeyStore.FileName);
        var stored = File.ReadAllText(file);

        var reopened = Store(Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(keyRing, "another-ring")))).Open(Subject);

        made.Keys.Should().NotBeNull();
        reopened.Keys.Should().BeNull();
        reopened.Problem.Should().Contain("cannot be read with the current key ring").And.Contain("turn notifications on again");
        File.ReadAllText(file).Should().Be(stored, "a new pair would cut off every device without a word");
    }

    [Fact]
    public void A_key_ring_folder_the_server_cannot_write_turns_push_off_with_the_fix()
    {
        // A file where the folder should be: no process, root included, can write beneath it.
        File.WriteAllText(keyRing, "not a folder");
        var protection = Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(
            new DirectoryInfo(Path.Combine(Path.GetTempPath(), $"drover-ring-{Guid.NewGuid():N}")));

        var opened = Store(protection).Open(Subject);

        opened.Keys.Should().BeNull();
        opened.Problem.Should().Contain("cannot write its Web Push keys").And.Contain("writable");
    }

    [Fact]
    public void The_stored_pair_does_not_hold_either_key_in_the_clear()
    {
        Directory.CreateDirectory(keyRing);
        var keys = Store(Microsoft.AspNetCore.DataProtection.DataProtectionProvider.Create(new DirectoryInfo(Path.Combine(keyRing, "ring")))).Open(Subject).Keys!;

        var stored = File.ReadAllText(Path.Combine(keyRing, PushKeyStore.FileName));

        stored.Should().NotContain(keys.PrivateKey).And.NotContain(keys.PublicKey);
        keys.ToString().Should().NotContain(keys.PrivateKey);
    }

    public void Dispose()
    {
        if (Directory.Exists(keyRing))
        {
            Directory.Delete(keyRing, recursive: true);
        }
        else if (File.Exists(keyRing))
        {
            File.Delete(keyRing);
        }
    }

    #endregion

    #region Private Methods

    private PushKeyStore Store(Microsoft.AspNetCore.DataProtection.IDataProtectionProvider protection) =>
        Store(keyRing, protection);

    private static PushKeyStore Store(string folder, Microsoft.AspNetCore.DataProtection.IDataProtectionProvider protection) =>
        new(folder, protection, NullLogger<PushKeyStore>.Instance);

    #endregion

    #region Racing Protection

    /// <summary>
    /// A protection provider that makes the winning server create the pair at the moment the losing server is about
    /// to insert its own, which is the window the insert has to close.
    /// </summary>
    private sealed class RacingProtection(
        Microsoft.AspNetCore.DataProtection.IDataProtectionProvider inner,
        Func<PushAvailability> win) : Microsoft.AspNetCore.DataProtection.IDataProtectionProvider
    {
        #region Public Methods

        public Microsoft.AspNetCore.DataProtection.IDataProtector CreateProtector(string purpose) =>
            new RacingProtector(inner.CreateProtector(purpose), win);

        #endregion
    }

    private sealed class RacingProtector(
        Microsoft.AspNetCore.DataProtection.IDataProtector inner,
        Func<PushAvailability> win) : Microsoft.AspNetCore.DataProtection.IDataProtector
    {
        #region Private Fields

        private int raced;

        #endregion

        #region Public Methods

        public Microsoft.AspNetCore.DataProtection.IDataProtector CreateProtector(string purpose) =>
            new RacingProtector(inner.CreateProtector(purpose), win);

        public byte[] Protect(byte[] plaintext)
        {
            if (Interlocked.Exchange(ref raced, 1) == 0)
            {
                win();
            }

            return inner.Protect(plaintext);
        }

        public byte[] Unprotect(byte[] protectedData) => inner.Unprotect(protectedData);

        #endregion
    }

    #endregion
}
