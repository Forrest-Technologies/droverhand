namespace Drover.Adapters.Docker;

/// <summary>
/// Reads, writes and lists files in a running container with short execs of fixed scripts (see <see cref="Scripts"/>).
/// The path is always an argument, so it is never parsed as shell.
/// </summary>
internal sealed class SandboxFiles(ExecRunner runner)
{
    #region Constants

    private const int MaxListingBytes = 16 * 1024 * 1024;

    private const int MaxErrorBytes = 4096;

    #endregion

    #region Public Methods

    public async Task<Stream> Read(string container, string path, CancellationToken cancellationToken)
    {
        var channel = await runner.Open(container, new ExecSpec(Scripts.ReadFile(Paths.Resolve(path)), null, [], false), cancellationToken);

        try
        {
            while (await channel.Next(cancellationToken) is { } frame)
            {
                if (!frame.IsError && !frame.Data.IsEmpty)
                {
                    return new ExecContentStream(channel, frame.Data);
                }
            }

            ThrowUnlessEmptyFile(await channel.Exit(cancellationToken));
            await channel.DisposeAsync();

            return new MemoryStream([], writable: false);
        }
        catch
        {
            await channel.DisposeAsync();
            throw;
        }
    }

    public async Task Write(string container, string path, Stream content, CancellationToken cancellationToken)
    {
        await using var channel = await runner.Open(
            container,
            new ExecSpec(Scripts.WriteFile(Paths.Resolve(path)), null, [], Input: true),
            cancellationToken);

        try
        {
            await channel.Write(content, cancellationToken);
        }
#pragma warning disable DRV0005
        catch (IOException)
        {
            // The script ended before it took all the input. Its exit code says why.
        }
#pragma warning restore DRV0005

        await channel.CompleteInput();
        var errors = await Drain(channel, cancellationToken);
        var exit = await channel.Exit(cancellationToken);

        if (exit.Code != 0)
        {
            throw errors.Contains("No space left", StringComparison.Ordinal) || errors.Contains("File too large", StringComparison.Ordinal)
                ? new SandboxProviderException(SandboxFailure.TooLarge, "The sandbox's disk is full, so the file was not written.")
                : new SandboxProviderException(SandboxFailure.Rejected, "The sandbox could not write the file there.");
        }
    }

    public async Task<IReadOnlyList<SandboxEntry>> List(string container, string path, CancellationToken cancellationToken)
    {
        var folder = Paths.Resolve(path);
        await using var channel = await runner.Open(container, new ExecSpec(Scripts.ListFiles(folder), null, [], false), cancellationToken);
        using var output = new MemoryStream();

        while (await channel.Next(cancellationToken) is { } frame)
        {
            if (!frame.IsError)
            {
                output.Write(frame.Data.Span);
            }

            if (output.Length > MaxListingBytes)
            {
                throw new SandboxProviderException(SandboxFailure.TooLarge, "The folder has more entries than can be listed.");
            }
        }

        ThrowUnlessListed(await channel.Exit(cancellationToken));

        return Parse(output.ToArray(), folder);
    }

    #endregion

    #region Private Methods

    private static void ThrowUnlessEmptyFile(ExecExit exit)
    {
        switch (exit.Code)
        {
            case 0:
                return;
            case Scripts.MissingExit:
                throw DockerFailures.FromStatus(404, null);
            case Scripts.WrongKindExit:
                throw new SandboxProviderException(SandboxFailure.Rejected, "That path is a folder, not a file.");
            default:
                throw new SandboxProviderException(SandboxFailure.Rejected, "The sandbox could not read the file.");
        }
    }

    private static void ThrowUnlessListed(ExecExit exit)
    {
        switch (exit.Code)
        {
            case 0:
                return;
            case Scripts.MissingExit:
                throw DockerFailures.FromStatus(404, null);
            case Scripts.WrongKindExit:
                throw new SandboxProviderException(SandboxFailure.Rejected, "That path is a file, not a folder.");
            default:
                throw new SandboxProviderException(SandboxFailure.Rejected, "The sandbox could not list the folder.");
        }
    }

    /// <summary>Reads the output to its end and returns the start of what went to standard error.</summary>
    private static async Task<string> Drain(ExecChannel channel, CancellationToken cancellationToken)
    {
        using var errors = new MemoryStream();

        while (await channel.Next(cancellationToken) is { } frame)
        {
            if (frame.IsError && errors.Length < MaxErrorBytes)
            {
                errors.Write(frame.Data.Span);
            }
        }

        return Encoding.UTF8.GetString(errors.ToArray());
    }

    /// <summary>Entries as <c>name NUL type NUL size NUL modified NUL</c>, the format the list script asks of find.</summary>
    private static List<SandboxEntry> Parse(byte[] output, string folder)
    {
        var fields = Encoding.UTF8.GetString(output).Split('\0');
        List<SandboxEntry> entries = [];

        for (var index = 0; index + 3 < fields.Length; index += 4)
        {
            if (!long.TryParse(fields[index + 2], CultureInfo.InvariantCulture, out var size)
                || !double.TryParse(fields[index + 3], CultureInfo.InvariantCulture, out var modified))
            {
                throw DockerFailures.Malformed();
            }

            entries.Add(new SandboxEntry(
                fields[index],
                $"{folder.TrimEnd('/')}/{fields[index]}",
                fields[index + 1] switch
                {
                    "f" => SandboxEntryKind.File,
                    "d" => SandboxEntryKind.Directory,
                    "l" => SandboxEntryKind.Symlink,
                    _ => SandboxEntryKind.Other,
                },
                size,
                DateTimeOffset.FromUnixTimeMilliseconds((long)(modified * 1000))));
        }

        return entries;
    }

    #endregion
}
