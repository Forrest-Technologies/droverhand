namespace Drover.Server.Tests;

/// <summary>The ADR index links each numbered decision so readers can find it in one place.</summary>
public sealed class AdrIndexTests
{
    #region Public Methods

    [Fact]
    public void Every_decision_record_is_listed_in_the_index()
    {
        var directory = Path.Combine(ComposeFile.Root, "docs", "adr");
        var index = File.ReadAllText(Path.Combine(directory, "README.md"));

        foreach (var file in Directory.EnumerateFiles(directory, "*.md"))
        {
            var name = Path.GetFileName(file);
            if (name.Length > 5 && name[4] == '-' && name[..4].All(char.IsAsciiDigit) && !name.StartsWith("0000-", StringComparison.Ordinal))
            {
                index.Should().Contain($"({name})");
            }
        }
    }

    #endregion
}
