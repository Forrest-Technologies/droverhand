namespace Drover.Connector.Tests.Companion;

/// <summary>The folder a phone offers as it keeps it, and the words about it. Every value below is a sample.</summary>
public sealed class PhoneFolderTests : IDisposable
{
    #region Private Fields

    private readonly TempFolder temp = new();

    private readonly RecordingLogger log = new();

    #endregion

    #region Public Methods

    public void Dispose() => temp.Dispose();

    #endregion

    #region Tests

    [Fact]
    public void With_no_file_no_folder_is_offered()
    {
        new PhoneFolderFile(Path.Combine(temp.Path, "none", "folder.json"), log).Read().Should().BeNull();
    }

    [Fact]
    public void The_folder_the_person_picked_is_kept_and_can_be_forgotten()
    {
        var file = Path.Combine(temp.Path, "kept", "folder.json");
        var folder = new PhoneFolder("content://sample.provider/tree/primary%3ADownload%2FBots", "Bots");

        new PhoneFolderFile(file, log).Write(folder).Should().BeTrue();
        new PhoneFolderFile(file, log).Read().Should().Be(folder);

        new PhoneFolderFile(file, log).Clear().Should().BeTrue();
        new PhoneFolderFile(file, log).Read().Should().BeNull();
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("null")]
    [InlineData("[]")]
    [InlineData("{\"tree\":\"\",\"name\":\"x\"}")]
    [InlineData("{\"name\":\"x\"}")]
    public void A_file_that_cannot_be_read_offers_no_folder(string content)
    {
        var file = Path.Combine(temp.Path, "folder.json");
        File.WriteAllText(file, content);

        new PhoneFolderFile(file, log).Read().Should().BeNull();
    }

    [Fact]
    public void Forgetting_a_folder_that_was_never_kept_is_fine() =>
        new PhoneFolderFile(Path.Combine(temp.Path, "never.json"), log).Clear().Should().BeTrue();

    [Fact]
    public void The_address_of_the_tree_is_never_in_the_words_a_bot_or_the_server_gets()
    {
        var folder = new PhoneFolder("content://sample.provider/tree/primary%3ASecret", "Bots");

        PhoneGuide.FolderWords(folder.Name).Should().NotContain("content:").And.Contain("Bots");
        new ConnectorFolderItem(FolderTreePath.RootName(folder.Name), FolderTreePath.RootName(folder.Name)).ToString().Should().NotContain("content:");
    }

    [Fact]
    public void The_sentence_with_no_folder_names_the_button_and_the_screen_says_what_the_folder_is_for()
    {
        FolderTreeJobs.NoFolderSentence.Should().Contain($"press {PhoneGuide.ChooseFolderWords}").And.Contain("Companion");
        PhoneGuide.NoFolderWords.Should().Contain("cannot run commands");
        PhoneGuide.FolderWords("Bots").Should().Contain("and nowhere else").And.Contain("cannot run commands");
        PhoneGuide.DownloadsSentence.Should().Contain("Downloads");
    }

    #endregion
}
