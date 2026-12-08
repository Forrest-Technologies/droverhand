namespace Drover.Engine.Tests.Mail;

/// <summary>
/// Reducing an HTML body to text. The reducer never runs a script, never throws on any input, and its walk over an
/// ampersand is bounded, so a body made of them costs one short look each rather than a walk to the end.
/// </summary>
public sealed class HtmlTextTests
{
    #region Tests

    [Theory]
    [InlineData("&#;")]
    [InlineData("&#x;")]
    [InlineData("&#xD800;")]
    [InlineData("&#xDFFF;")]
    [InlineData("&#1114112;")]
    [InlineData("&#0;")]
    [InlineData("&#-1;")]
    [InlineData("&")]
    [InlineData("&;")]
    [InlineData("&notareference;")]
    public void No_input_makes_the_reducer_throw(string html)
    {
        var reduced = HtmlText.ToText(html);

        reduced.Should().NotBeNull();
    }

    [Fact]
    public void A_surrogate_code_point_is_left_as_written()
    {
        HtmlText.ToText("before &#xD800; after").Should().Be("before &#xD800; after");
    }

    [Fact]
    public void The_common_references_and_numeric_ones_are_decoded()
    {
        HtmlText.ToText("a &amp; b &lt;c&gt; &quot;d&quot; &#65;&#x42;").Should().Be("a & b <c> \"d\" AB");
    }

    [Fact]
    public void Tags_are_removed_block_elements_become_lines_and_scripts_are_dropped()
    {
        var html = "<html><head><style>p{color:red}</style></head><body><p>First <b>bold</b></p><script>alert('x')</script><p>Second</p></body></html>";

        HtmlText.ToText(html).Should().Be("First bold\nSecond");
    }

    [Fact]
    public void A_megabyte_of_ampersands_is_reduced_well_under_a_second()
    {
        var html = new string('&', 1024 * 1024);
        var watch = Stopwatch.StartNew();

        var reduced = HtmlText.ToText(html);

        watch.Stop();
        reduced.Should().HaveLength(html.Length);
        watch.Elapsed.Should().BeLessThan(TimeSpan.FromSeconds(1));
    }

    [Fact]
    public void A_short_ampersand_run_is_not_a_reference()
    {
        HtmlText.ToText("&amp").Should().Be("&amp");
        HtmlText.ToText("a&#10;b").Should().Be("a\nb");
    }

    #endregion
}
