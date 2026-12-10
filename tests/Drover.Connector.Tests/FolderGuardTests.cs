namespace Drover.Connector.Tests;

/// <summary>
/// <see cref="FolderGuard"/> against real folders, files and links in a temporary folder. The connector decides
/// these on the person's own computer, so the server cannot widen what a job reaches.
/// </summary>
public sealed class FolderGuardTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Tests

    [Fact]
    public void A_path_inside_is_allowed()
    {
        var site = temp.Folder("site");
        var file = temp.File("site/index.html", "hi");

        Guard(site).Resolve("index.html").Should().Be(file);
        Guard(site).Resolve(file).Should().Be(file);
    }

    [Fact]
    public void A_path_outside_is_refused()
    {
        var site = temp.Folder("site");
        var outside = temp.File("secret.txt", "no");

        var reading = () => Guard(site).Resolve(outside);

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.OutsideSentence);
    }

    [Fact]
    public void Dot_dot_is_refused()
    {
        var site = temp.Folder("site");
        temp.File("secret.txt", "no");
        temp.Folder("site/sub");

        var reading = () => Guard(site).Resolve("sub/../../secret.txt");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.OutsideSentence);
        Guard(site).Resolve("sub/../inside.txt").Should().Be(Path.Combine(site, "inside.txt"), "a step back that stays inside is fine");
    }

    [Fact]
    public void A_link_out_of_the_folder_is_refused()
    {
        var site = temp.Folder("site");
        var outside = temp.Folder("outside");
        temp.File("outside/secret.txt", "no");
        Directory.CreateSymbolicLink(Path.Combine(site, "door"), outside);

        var reading = () => Guard(site).Resolve("door/secret.txt");

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.OutsideSentence);
    }

    [Fact]
    public void A_link_that_stays_inside_is_followed()
    {
        var site = temp.Folder("site");
        var docs = temp.Folder("site/docs");
        temp.File("site/docs/a.md", "a");
        Directory.CreateSymbolicLink(Path.Combine(site, "alias"), docs);

        Guard(site).Resolve("alias/a.md").Should().Be(Path.Combine(docs, "a.md"));
    }

    [Fact]
    public void A_sibling_with_the_same_prefix_is_refused()
    {
        var site = temp.Folder("site");
        temp.Folder("site-old");
        var sibling = temp.File("site-old/index.html", "old");

        var reading = () => Guard(site).Resolve(sibling);

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.OutsideSentence);
    }

    [Fact]
    public void A_write_through_a_final_link_is_refused()
    {
        var site = temp.Folder("site");
        var target = temp.File("site/real.txt", "real");
        File.CreateSymbolicLink(Path.Combine(site, "link.txt"), target);

        var writing = () => Guard(site).Resolve("link.txt", write: true);

        writing.Should().Throw<ConnectorRefusedException>().WithMessage("*link*");
        Guard(site).Resolve("link.txt").Should().Be(target, "reading through a link inside the folder is allowed");
    }

    [Fact]
    public void The_connectors_own_config_is_refused()
    {
        var home = temp.Folder("home");
        var config = temp.Folder("home/.config/drover-connector");
        temp.File("home/.config/drover-connector/credential.json", "{}");

        var guard = new FolderGuard([new ConnectorFolderItem("home", home)], config);
        var reading = () => guard.Resolve(".config/drover-connector/credential.json");
        var offering = () => new FolderGuard([new ConnectorFolderItem("config", config)], config);

        reading.Should().Throw<ConnectorRefusedException>().WithMessage(FolderGuard.ConfigSentence);
        offering.Should().Throw<ConnectorRefusedException>();
    }

    [Fact]
    public void The_filesystem_root_cannot_be_offered()
    {
        var root = Path.GetPathRoot(temp.Path)!;

        var offering = () => new FolderGuard([new ConnectorFolderItem("root", root)], null);

        offering.Should().Throw<ConnectorRefusedException>().WithMessage("*root*");
    }

    [Fact]
    public void Case_follows_the_file_system()
    {
        var site = temp.Folder("site");
        temp.Folder("Other");
        var differentCase = Path.Combine(temp.Path, "SITE", "x.txt");
        var ignoresCase = Directory.Exists(Path.Combine(temp.Path, "SITE"));

        var reading = () => Guard(site).Resolve(differentCase);

        if (ignoresCase)
        {
            reading().Should().Be(Path.Combine(site, "x.txt"), "the file system spells the folder site, and that is what is compared");
        }
        else
        {
            reading.Should().Throw<ConnectorRefusedException>("SITE is another folder on a file system that keeps case");
        }
    }

    [Fact]
    public void A_folder_is_chosen_by_its_name_or_a_path_inside()
    {
        var site = temp.Folder("site");
        var sub = temp.Folder("site/sub");

        Guard(site).ResolveFolder("site").Should().Be(site);
        Guard(site).ResolveFolder(null).Should().Be(site);
        Guard(site).ResolveFolder("sub").Should().Be(sub);
    }

    #endregion

    #region Private Methods

    private FolderGuard Guard(string folder) =>
        new([new ConnectorFolderItem(Path.GetFileName(folder), folder)], Path.Combine(temp.Path, "config"));

    #endregion
}
