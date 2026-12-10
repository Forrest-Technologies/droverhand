namespace Drover.Native.Desktop.Tests;

/// <summary>
/// The stand-in for the screen driver as a test sees it: a pin made for the stand-in's own program files, a package
/// of them served by a sample address that is never dialed, the script of what each tool answers, and the log the
/// child writes of what it was started with and sent. The pinned driver itself is never run by a test.
/// </summary>
internal sealed class FakeDriver : IDisposable
{
    #region Private Fields

    private readonly DirectoryInfo folder = Directory.CreateTempSubdirectory("drover-fake-driver-");

    private readonly JsonObject script = [];

    #endregion

    #region Constants

    public const string System = "sample-system";

    public const string Version = "0.0.1";

    #endregion

    #region Constructors

    public FakeDriver()
    {
        var built = Path.Combine(AppContext.BaseDirectory, "fake-driver");
        List<string> programs = [.. Directory.GetFiles(built, "fake-screen-driver*").Where(file => !file.EndsWith(".pdb", StringComparison.Ordinal)).Order(StringComparer.Ordinal)];
        var run = programs.Single(file => Path.GetFileName(file) is "fake-screen-driver" or "fake-screen-driver.exe");

        using (var packed = new MemoryStream())
        {
            using (var archive = new ZipArchive(packed, ZipArchiveMode.Create, leaveOpen: true))
            {
                foreach (var program in programs)
                {
                    archive.CreateEntryFromFile(program, In(program));
                }

                // A file the pin does not list, which must stay in the package.
                using var extra = archive.CreateEntry("sample/install.sh").Open();
                extra.Write("echo sample"u8);
            }

            Package = packed.ToArray();
        }

        var real = DriverPin.Read();
        Dictionary<string, string> environment = new(real.Environment)
        {
            ["FAKE_DRIVER_LOG"] = LogFile,
            ["FAKE_DRIVER_SCRIPT"] = ScriptFile,

            // The stand-in is a .NET program, so it is told where the tests' own runtime is.
            ["DOTNET_ROOT"] = Path.GetFullPath(Path.Combine(RuntimeEnvironment.GetRuntimeDirectory(), "..", "..", "..")),
        };

        Pin = new DriverPin(
            "fake-screen-driver",
            Version,
            real.Arguments,
            environment,
            new Dictionary<string, DriverArtifact>
            {
                [System] = new(
                    new Uri("https://packages.sample.invalid/fake-screen-driver.whl"),
                    Hash(Package),
                    Package.Length,
                    In(run),
                    [.. programs.Select(program => new DriverFile(In(program), Hash(File.ReadAllBytes(program)), new FileInfo(program).Length))]),
            });
        File.WriteAllText(ScriptFile, "{}");
    }

    #endregion

    #region Properties

    /// <summary>A screen system with nothing to refuse: no window is elevated, nothing is locked, each app is named after its process.</summary>
    public static ScreenSystem Plain { get; } = new(pid => $"sample-app-{pid}", _ => Task.FromResult(false), _ => false, (_, _) => null);

    public DriverPin Pin { get; }

    /// <summary>The package as the sample address serves it. A test that changes it serves a package that is not the pinned one.</summary>
    public byte[] Package { get; set; }

    /// <summary>The addresses the package was asked for, in order.</summary>
    public List<Uri> Fetched { get; } = [];

    public string LogFile => Path.Combine(folder.FullName, "log.jsonl");

    public string KeptFolder => Path.Combine(folder.FullName, "kept");

    /// <summary>The program the app starts, where the store keeps it.</summary>
    public string KeptProgram => Path.Combine(KeptFolder, Version, Pin.Artifacts[System].Files.Single(file => file.Path == Pin.Artifacts[System].Run).Name);

    private string ScriptFile => Path.Combine(folder.FullName, "script.json");

    #endregion

    #region Public Methods

    /// <summary>A PNG's first bytes, which is all the screen reads of a picture: its signature and its size.</summary>
    public static byte[] Png(int width, int height)
    {
        var png = new byte[24];
        new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13, (byte)'I', (byte)'H', (byte)'D', (byte)'R' }.CopyTo(png, 0);
        BinaryPrimitives.WriteInt32BigEndian(png.AsSpan(16), width);
        BinaryPrimitives.WriteInt32BigEndian(png.AsSpan(20), height);
        return png;
    }

    /// <summary>What a tool answers from now on: its structured part, and a picture where one is given.</summary>
    public void Answers(string tool, JsonObject structured, byte[]? picture = null, bool isError = false)
    {
        JsonArray content = [];

        if (picture is not null)
        {
            content.Add(new JsonObject { ["type"] = "image", ["mimeType"] = "image/png", ["data"] = Convert.ToBase64String(picture) });
        }

        Scripted(tool, new JsonObject { ["content"] = content, ["structuredContent"] = structured, ["isError"] = isError });
    }

    /// <summary>Makes a tool misbehave in one of the ways the stand-in knows: <c>@too-long</c>, <c>@silent</c> or <c>@noise</c>.</summary>
    public void Misbehaves(string tool, string how) => Scripted(tool, how);

#pragma warning disable RS0030 // The sample address stands in for the network.
    public DriverStore Store() =>
        new(Pin, System, KeptFolder, () => new HttpClient(new Packages(this), disposeHandler: true), NullLogger.Instance);
#pragma warning restore RS0030

    public DriverScreenSource Source(ScreenSystem? system = null, IStopKey? stopKey = null, Func<ScreenFacts>? facts = null, ScreenProbes? probes = null) =>
        new(Pin, Store(), system ?? Plain, stopKey, "1.2.3", NullLogger.Instance, facts, probes: probes);

    public async Task<CuaDriverScreen> Start(ScreenSystem? system = null, IStopKey? stopKey = null) =>
        (CuaDriverScreen)await Source(system, stopKey).Start(() => { }, TestContext.Current.CancellationToken);

    /// <summary>Every line the child wrote to its log.</summary>
    public IReadOnlyList<JsonObject> Log()
    {
        if (!File.Exists(LogFile))
        {
            return [];
        }

        // The child may be writing a line at this moment. Windows refuses a reader that does not let it, and a line
        // is whole only once its end is written.
        using var file = new FileStream(LogFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
        using var reader = new StreamReader(file);
        var written = reader.ReadToEnd();
        var whole = written[..(written.LastIndexOf('\n') + 1)];
        return [.. whole.Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(line => JsonNode.Parse(line)!.AsObject())];
    }

    /// <summary>The environment the child was started with.</summary>
    public JsonObject Environment() => Log().Single(entry => (string?)entry["event"] == "started")["environment"]!.AsObject();

    /// <summary>Every message the app sent the child, in order.</summary>
    public IReadOnlyList<JsonObject> Sent() =>
        [.. Log().Where(entry => (string?)entry["event"] == "message").Select(entry => entry["message"]!.AsObject())];

    /// <summary>Every tool the app called, with its arguments, in order.</summary>
    public IReadOnlyList<(string Tool, JsonObject Arguments)> Calls() =>
        [.. Sent().Where(message => (string?)message["method"] == "tools/call")
            .Select(message => ((string)message["params"]!["name"]!, message["params"]!["arguments"]!.AsObject()))];

    /// <summary>
    /// Removes the folder. A child the app ended is stopped without waiting, and Windows keeps a program's file
    /// until its process is gone, so a refusal there is tried again for a few seconds.
    /// </summary>
    public void Dispose()
    {
        for (var attempt = 1; attempt < 100 && TryDelete() is not null; attempt++)
        {
            Thread.Sleep(50);
        }

        if (folder.Exists)
        {
            folder.Delete(recursive: true);
        }
    }

    private Exception? TryDelete()
    {
        try
        {
            folder.Delete(recursive: true);
            return null;
        }
        catch (Exception held) when (held is UnauthorizedAccessException or IOException)
        {
            return held;
        }
    }

    #endregion

    #region Private Methods

    private void Scripted(string tool, JsonNode answer)
    {
        script[tool] = answer;
        File.WriteAllText(ScriptFile, script.ToJsonString());
    }

    private static string In(string program) => $"fake_driver/bin/{Path.GetFileName(program)}";

    private static string Hash(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    #endregion

    #region Nested Types

    /// <summary>The sample address the package is fetched from. Nothing leaves the test.</summary>
    private sealed class Packages(FakeDriver driver) : HttpMessageHandler
    {
        #region Protected Methods

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            driver.Fetched.Add(request.RequestUri!);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(driver.Package) });
        }

        #endregion
    }

    #endregion
}
