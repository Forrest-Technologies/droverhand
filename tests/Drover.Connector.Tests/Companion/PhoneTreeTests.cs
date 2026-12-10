namespace Drover.Connector.Tests.Companion;

/// <summary>What a bot is shown of a window on a phone. Every name and text below is a sample.</summary>
public sealed class PhoneTreeTests
{
    #region Private Fields

    private static readonly PhoneBounds box = new(0, 0, 100, 40);

    private int keys;

    #endregion

    #region Tests

    [Fact]
    public void Each_node_that_says_something_is_a_line_and_only_what_can_be_used_has_an_id()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.FrameLayout", children:
            [
                Node("android.widget.TextView", "Inbox (sample)"),
                Node("android.widget.LinearLayout", children:
                [
                    Node("android.widget.Button", "Reply", traits: PhoneTraits.Clickable),
                    Node("android.widget.EditText", "Search", traits: PhoneTraits.Editable | PhoneTraits.Focused),
                    Node("android.widget.CheckBox", description: "Starred", traits: PhoneTraits.Clickable | PhoneTraits.Checkable | PhoneTraits.Checked),
                    Node("android.widget.Button", "Send", traits: PhoneTraits.Clickable | PhoneTraits.Disabled),
                ]),
                Node("androidx.recyclerview.widget.RecyclerView", traits: PhoneTraits.Scrollable, children:
                [
                    Node("android.widget.TextView", "First message (sample)"),
                ]),
            ]));

        tree.Text.Should().Be(
            """
            TextView "Inbox (sample)"
            Button "Reply" [e1]
            EditText "Search" (focused) [e2]
            CheckBox "Starred" (checked) [e3]
            Button "Send" (off)
            RecyclerView (scrolls) [e4]
              TextView "First message (sample)"
            """.ReplaceLineEndings("\n"));
        tree.Elements.Keys.Should().BeEquivalentTo("e1", "e2", "e3", "e4");
        tree.Elements["e1"].Should().NotBe(tree.Elements["e2"], "each id stands for its own node");
    }

    [Fact]
    public void What_a_password_field_holds_is_never_written()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.LinearLayout", children:
            [
                Node("android.widget.EditText", "sample-secret-1", "Password", traits: PhoneTraits.Editable | PhoneTraits.Password),
                Node("android.widget.EditText", "sample-secret-2", traits: PhoneTraits.Editable | PhoneTraits.Password),
            ]));

        tree.Text.Should().Be(
            """
            EditText "Password" (password field) [e1]
            EditText "(hidden)" (password field) [e2]
            """.ReplaceLineEndings("\n"));
        tree.Text.Should().NotContain("sample-secret");
    }

    [Fact]
    public void A_nodes_words_are_one_plain_line_cut_at_the_limit()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.LinearLayout", children:
            [
                Node("android.widget.TextView", "  one\n\ttwo \u0007 \"three\"  "),
                Node("android.widget.TextView", new string('a', PhoneTree.MaxTextCharacters + 50)),
                Node("bad kind \"] [e9]", "Odd"),
                Node(null, "   "),
            ]));

        var lines = tree.Text.Split('\n');
        lines[0].Should().Be("TextView \"one two 'three'\"");
        lines[1].Should().Be($"TextView \"{new string('a', PhoneTree.MaxTextCharacters)}…\"");
        lines[2].Should().Be("node \"Odd\"", "a class name is written only when it is a plain name");
        lines.Should().HaveCount(3, "a node with nothing to say and nothing to use is no line");
        tree.Elements.Should().BeEmpty("text on the screen cannot make an element id");
    }

    [Fact]
    public void A_node_with_no_area_is_left_out_with_what_is_inside_it()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.FrameLayout", children:
            [
                Node("android.widget.Button", "Off screen", traits: PhoneTraits.Clickable, bounds: new PhoneBounds(10, 10, 10, 50), children:
                [
                    Node("android.widget.TextView", "Inside it"),
                ]),
                Node("android.widget.Button", "On screen", traits: PhoneTraits.Clickable),
            ]));

        tree.Text.Should().Be("Button \"On screen\" [e1]");
    }

    [Fact]
    public void A_tree_past_the_limit_is_cut_and_says_so()
    {
        List<PhoneNode> many = [.. Enumerable.Range(0, PhoneTree.MaxNodes + 10).Select(index => Node("android.widget.TextView", $"Row {index}"))];

        var tree = PhoneTree.Write(Node("android.widget.FrameLayout", children: many));

        var lines = tree.Text.Split('\n');
        lines.Should().HaveCount(PhoneTree.MaxNodes, "the root counts as one node, then the cut line");
        lines[^1].Should().Be(ScreenJobs.TreeCutLine);
        lines[^2].Should().Be($"TextView \"Row {PhoneTree.MaxNodes - 2}\"");
    }

    [Fact]
    public void A_tree_deeper_than_the_limit_ends_there()
    {
        var deep = Node("android.widget.TextView", "Bottom");

        for (var level = 0; level < PhoneTree.MaxDepth + 5; level++)
        {
            deep = Node("android.widget.FrameLayout", children: [deep]);
        }

        PhoneTree.Write(deep).Text.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private PhoneNode Node(
        string? kind,
        string? text = null,
        string? description = null,
        PhoneTraits traits = PhoneTraits.None,
        PhoneBounds? bounds = null,
        IReadOnlyList<PhoneNode>? children = null) =>
        new(keys++, kind, text, description, bounds ?? box, traits, children ?? []);

    #endregion
}
