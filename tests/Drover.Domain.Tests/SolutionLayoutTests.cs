namespace Drover.Domain.Tests;

/// <summary>
/// Holds the dependency direction in docs/architecture/01-solution-layout.md.
/// A new project reference fails here until this table says it is allowed.
/// </summary>
public sealed class SolutionLayoutTests
{
    #region Private Fields

    private static readonly Dictionary<string, string[]> allowedReferences = new()
    {
        ["Drover.Contracts"] = [],
        ["Drover.Domain"] = ["Drover.Contracts"],
        ["Drover.Data"] = ["Drover.Domain"],
        ["Drover.Engine"] = ["Drover.Data", "Drover.Domain", "Drover.Contracts"],
        ["Drover.Agents"] = ["Drover.Data", "Drover.Domain"],
        ["Drover.Adapters.Anthropic"] = ["Drover.Domain"],
        ["Drover.Adapters.Bland"] = ["Drover.Domain"],
        ["Drover.Adapters.OpenAICompatible"] = ["Drover.Domain"],
        ["Drover.Adapters.Gemini"] = ["Drover.Domain"],
        ["Drover.Adapters.Venice"] = ["Drover.Domain"],
        ["Drover.Adapters.Mcp"] = ["Drover.Domain"],
        ["Drover.Adapters.LocalFiles"] = ["Drover.Domain"],
        ["Drover.Adapters.DataProtection"] = ["Drover.Domain", "Drover.Data"],
        ["Drover.Adapters.E2B"] = ["Drover.Domain"],
        ["Drover.Adapters.Docker"] = ["Drover.Domain"],
        ["Drover.Adapters.WebPush"] = ["Drover.Domain"],
        ["Drover.Adapters.ExpoPush"] = ["Drover.Domain"],
        ["Drover.Adapters.Honcho"] = ["Drover.Domain"],
        ["Drover.Adapters.SearXng"] = ["Drover.Domain"],
        ["Drover.Adapters.GitHub"] = ["Drover.Domain"],
        ["Drover.Adapters.SystemOne"] = ["Drover.Domain"],
        ["Drover.Adapters.LiveAvatars"] = ["Drover.Domain"],
        // A service of its own beside the server, with no DroverHand reference (docs/adr/0040).
        ["Drover.ClaudeRunner"] = [],
        ["Drover.EngineGate"] = [],
        // The program on a person's own computer: it speaks the job contracts only, never the server's code
        // (docs/architecture/23-local-connector.md).
        ["Drover.Connector"] = ["Drover.Contracts"],
        ["Drover.Connector.Cli"] = ["Drover.Connector"],
        // The Android companion hosts the connector on a phone (doc 24).
        ["Drover.Companion"] = ["Drover.Connector"],
        ["Drover.Client"] = ["Drover.Contracts"],
        ["Drover.Presentation"] = ["Drover.Client", "Drover.Contracts"],
        // The desktop head alone runs the connector (doc 23, layer 4); its item group says so.
        ["Drover.Native"] = ["Drover.Presentation", "Drover.Client", "Drover.Contracts", "Drover.Connector"],
        ["Drover.Server"] =
        [
            "Drover.Engine",
            "Drover.Agents",
            "Drover.Adapters.Anthropic",
            "Drover.Adapters.Bland",
            "Drover.Adapters.OpenAICompatible",
            "Drover.Adapters.Gemini",
            "Drover.Adapters.Venice",
            "Drover.Adapters.Mcp",
            "Drover.Adapters.LocalFiles",
            "Drover.Adapters.DataProtection",
            "Drover.Adapters.E2B",
            "Drover.Adapters.Docker",
            "Drover.Adapters.WebPush",
            "Drover.Adapters.ExpoPush",
            "Drover.Adapters.Honcho",
            "Drover.Adapters.SearXng",
            "Drover.Adapters.SystemOne",
            "Drover.Adapters.GitHub",
            "Drover.Adapters.LiveAvatars",
        ],
    };

    private static readonly string[] clientProjects =
        ["Drover.Client", "Drover.Presentation", "Drover.Native"];

    private static readonly string[] serverOnlyProjects = ["Drover.Domain", "Drover.Data", "Drover.Engine"];

    #endregion

    #region Public Methods

    [Fact]
    public void Every_source_project_is_in_the_layout_table()
    {
        var projects = FindSourceProjects().Select(ProjectName);

        projects.Should().BeEquivalentTo(allowedReferences.Keys);
    }

    [Fact]
    public void Project_references_follow_the_dependency_direction()
    {
        foreach (var project in FindSourceProjects())
        {
            var name = ProjectName(project);

            ReadProjectReferences(project).Should().BeSubsetOf(
                allowedReferences[name],
                $"{name} may only reference what docs/architecture/01-solution-layout.md allows");
        }
    }

    [Fact]
    public void Domain_never_references_model_vendor_packages_even_when_the_code_does_not_use_them()
    {
        var references = XDocument.Load(FindSourceProject("Drover.Domain"))
            .Descendants("PackageReference")
            .Select(reference => reference.Attribute("Include")?.Value ?? string.Empty);
        references.Should().NotContain(reference => reference.StartsWith("Microsoft.Extensions.AI", StringComparison.Ordinal)
            || reference.StartsWith("OpenAI", StringComparison.Ordinal)
            || reference.StartsWith("Microsoft.Agents", StringComparison.Ordinal));
    }

    [Fact]
    public void Only_the_compatible_protocol_adapter_references_the_openai_sdk()
    {
        var projects = FindSourceProjects().Where(project => XDocument.Load(project)
            .Descendants("PackageReference")
            .Any(reference => reference.Attribute("Include")?.Value is "OpenAI" or "Microsoft.Extensions.AI.OpenAI"));
        projects.Select(ProjectName).Should().Equal("Drover.Adapters.OpenAICompatible");
    }

    [Fact]
    public void Engine_never_references_an_adapter_or_the_agent_runtime()
    {
        var references = ReadProjectReferences(FindSourceProject("Drover.Engine"));

        references.Should().NotContain(reference =>
            reference.StartsWith("Drover.Adapters.", StringComparison.Ordinal) || reference == "Drover.Agents");
    }

    [Fact]
    public void Clients_never_reference_server_side_projects()
    {
        foreach (var client in clientProjects)
        {
            ReadProjectReferences(FindSourceProject(client)).Should().NotIntersectWith(serverOnlyProjects);
        }
    }

    [Fact]
    public void The_native_client_is_only_in_its_own_solution()
    {
        // It needs workloads the main solution's build does not have (docs/architecture/18-native-client.md).
        var root = FindRepositoryRoot();
        XDocument.Load(Path.Combine(root, "Drover.slnx")).Descendants("Project")
            .Should().NotContain(project => project.Attribute("Path")!.Value.EndsWith(
                "Drover.Native.csproj", StringComparison.Ordinal));
        XDocument.Load(Path.Combine(root, "Drover.Native.slnx")).Descendants("Project")
            .Should().ContainSingle(project => project.Attribute("Path")!.Value.EndsWith(
                "Drover.Native.csproj", StringComparison.Ordinal));
    }

    [Fact]
    public void Only_the_solution_format_slnx_is_present()
    {
        Directory.GetFiles(FindRepositoryRoot(), "*.sln").Should().BeEmpty();
    }

    #endregion

    #region Repository Lookup

    private static string FindRepositoryRoot()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);

        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, "Drover.slnx")))
        {
            directory = directory.Parent;
        }

        return directory?.FullName
            ?? throw new InvalidOperationException("Drover.slnx was not found above the test directory.");
    }

    private static string[] FindSourceProjects() =>
        Directory.GetFiles(Path.Combine(FindRepositoryRoot(), "src"), "*.csproj", SearchOption.AllDirectories);

    private static string FindSourceProject(string name) =>
        FindSourceProjects().Single(project => ProjectName(project) == name);

    private static string ProjectName(string projectPath) => Path.GetFileNameWithoutExtension(projectPath);

    private static List<string> ReadProjectReferences(string projectPath) =>
    [
        .. XDocument.Load(projectPath)
            .Descendants("ProjectReference")
            .Select(reference => reference.Attribute("Include")?.Value ?? string.Empty)
            .Select(include => Path.GetFileNameWithoutExtension(include.Replace('\\', '/')))
    ];

    #endregion
}
