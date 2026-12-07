namespace Drover.Client.Tests.Threads;

public sealed class QuoteExcerptTests
{
    #region Public Methods

    [Fact]
    public void A_short_message_is_quoted_whole() => QuoteExcerpt.Of("A short message").Should().Be("A short message");

    [Fact]
    public void A_long_message_is_cut_at_280_characters_on_a_grapheme_with_an_ellipsis()
    {
        var text = $"{new string('a', 278)}👩‍💻more";
        var excerpt = QuoteExcerpt.Of(text);

        excerpt.Should().Be($"{new string('a', 278)}…");
        excerpt.Length.Should().BeLessThanOrEqualTo(QuoteExcerpt.MaxCharacters);
    }

    [Fact]
    public void Whitespace_runs_collapse_to_one_space() => QuoteExcerpt.Of("  One\n\t two  ").Should().Be("One two");

    [Fact]
    public void A_message_with_only_files_is_quoted_by_its_first_file_name()
    {
        var file = new FileResponse(Guid.NewGuid(), "report.txt", "text/plain", "text", 12);

        var message = new MessageResponse(Guid.NewGuid(), Guid.NewGuid(), 1, "user", null,
            [new MessagePartResponse("file") { File = file },
                new MessagePartResponse("file") { File = file with { Name = "later.txt" } }], DateTimeOffset.UnixEpoch);

        QuoteExcerpt.Of(message).Should().Be("report.txt");
    }

    #endregion
}
