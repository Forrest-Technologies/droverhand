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
    public void Each_node_that_says_something_or_can_be_used_is_a_line_with_an_id_and_its_middle()
    {
        var tree = Write(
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
            TextView "Inbox (sample)" [e1] at 50,20
            Button "Reply" [e2] at 50,20
            EditText "Search" (focused) [e3] at 50,20
            CheckBox "Starred" (checked) [e4] at 50,20
            Button "Send" (off) [e5] at 50,20
            RecyclerView (scrolls) [e6] at 50,20
              TextView "First message (sample)" [e7] at 50,20
            """.ReplaceLineEndings("\n"));
        tree.Elements.Keys.Should().BeEquivalentTo("e1", "e2", "e3", "e4", "e5", "e6", "e7");
        tree.Elements["e1"].Should().NotBe(tree.Elements["e2"], "each id stands for its own node");
    }

    [Fact]
    public void What_a_password_field_holds_is_never_written()
    {
        var tree = Write(
            Node("android.widget.LinearLayout", children:
            [
                Node("android.widget.EditText", "sample-secret-1", "Password", traits: PhoneTraits.Editable | PhoneTraits.Password),
                Node("android.widget.EditText", "sample-secret-2", traits: PhoneTraits.Editable | PhoneTraits.Password),
            ]));

        tree.Text.Should().Be(
            """
            EditText "Password" (password field) [e1] at 50,20
            EditText "(hidden)" (password field) [e2] at 50,20
            """.ReplaceLineEndings("\n"));
        tree.Text.Should().NotContain("sample-secret");
    }

    [Fact]
    public void A_nodes_words_are_one_plain_line_cut_at_the_limit()
    {
        var tree = Write(
            Node("android.widget.LinearLayout", children:
            [
                Node("android.widget.TextView", "  one\n\ttwo \u0007 \"three\"  "),
                Node("android.widget.TextView", new string('a', PhoneTree.MaxTextCharacters + 50)),
                Node("bad kind \"] [e9]", "Odd"),
                Node(null, "   "),
            ]));

        var lines = tree.Text.Split('\n');
        lines[0].Should().Be("TextView \"one two 'three'\" [e1] at 50,20");
        lines[1].Should().Be($"TextView \"{new string('a', PhoneTree.MaxTextCharacters)}…\" [e2] at 50,20");
        lines[2].Should().Be("node \"Odd\" [e3] at 50,20", "a class name is written only when it is a plain name, and text cannot write an id");
        lines.Should().HaveCount(3, "a node with nothing to say and nothing to use is no line");
        tree.Elements.Keys.Should().BeEquivalentTo("e1", "e2", "e3");
    }

    [Fact]
    public void A_node_with_no_area_is_left_out_with_what_is_inside_it()
    {
        var tree = Write(
            Node("android.widget.FrameLayout", children:
            [
                Node("android.widget.Button", "Off screen", traits: PhoneTraits.Clickable, bounds: new PhoneBounds(10, 10, 10, 50), children:
                [
                    Node("android.widget.TextView", "Inside it"),
                ]),
                Node("android.widget.Button", "On screen", traits: PhoneTraits.Clickable),
            ]));

        tree.Text.Should().Be("Button \"On screen\" [e1] at 50,20");
    }

    [Fact]
    public void A_tree_past_the_limit_is_cut_and_says_so()
    {
        List<PhoneNode> many = [.. Enumerable.Range(0, PhoneTree.MaxNodes + 10).Select(index => Node("android.widget.TextView", $"Row {index}"))];

        var tree = Write(Node("android.widget.FrameLayout", children: many));

        var lines = tree.Text.Split('\n');
        lines.Should().HaveCount(PhoneTree.MaxNodes, "the root counts as one node, then the cut line");
        lines[^1].Should().Be(ScreenJobs.TreeCutLine);
        lines[^2].Should().Be($"TextView \"Row {PhoneTree.MaxNodes - 2}\" [e{PhoneTree.MaxNodes - 1}] at 50,20");
    }

    [Fact]
    public void A_tree_deeper_than_the_limit_ends_there()
    {
        var deep = Node("android.widget.TextView", "Bottom");

        for (var level = 0; level < PhoneTree.MaxDepth + 5; level++)
        {
            deep = Node("android.widget.FrameLayout", children: [deep]);
        }

        Write(deep).Text.Should().BeEmpty();
    }

    [Fact]
    public void Each_point_is_in_the_pictures_pixels_and_a_part_off_the_picture_has_none()
    {
        // A window from y 100 to 2300 on a 1080 wide display, pictured at 628 by 1280.
        var window = new PhoneBounds(0, 100, 1080, 2300);
        var picture = PhonePicture.Scaled(window.Width, window.Height);

        var tree = PhoneTree.Write(
            Node("android.widget.FrameLayout", bounds: window, children:
            [
                Node("android.widget.TextView", "Find & Ask (sample)", bounds: new PhoneBounds(700, 200, 1000, 300)),
                Node("android.widget.Button", "Half off (sample)", traits: PhoneTraits.Clickable, bounds: new PhoneBounds(900, 2200, 1300, 2400)),
                Node("android.widget.Button", "Above (sample)", traits: PhoneTraits.Clickable, bounds: new PhoneBounds(0, 0, 1080, 90)),
            ]),
            window,
            picture);

        var lines = tree.Text.Split('\n');
        lines[0].Should().Be("TextView \"Find & Ask (sample)\" [e1] at 494,87", "text with no button of its own gets an id and its middle");
        lines[1].Should().Be("Button \"Half off (sample)\" [e2] at 575,1250", "the middle is of the part the picture shows");
        lines[2].Should().Be("Button \"Above (sample)\" [e3]", "a node the picture does not show has no point to tap");

        PhonePicture.OnDisplay(window, picture, 494, 87).Should().Be((850, 250), "the point leads back to the middle it was read from");
    }

    [Fact]
    public void A_tree_read_without_a_picture_has_element_ids_and_no_points()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.Button", "Open", traits: PhoneTraits.Clickable),
            box,
            new ScreenSize(box.Width, box.Height),
            includePoints: false);

        tree.Text.Should().Be("Button \"Open\" [e1]");
        tree.Elements.Should().ContainKey("e1");
    }

    [Fact]
    public void A_large_tree_only_keeps_ids_for_complete_lines_that_fit()
    {
        var label = new string('a', PhoneTree.MaxTextCharacters);
        var root = Node("List", children: [.. Enumerable.Range(0, 500).Select(_ => Node("TextView", label))]);
        var tree = Write(root);
        var lines = tree.Text.Split('\n');

        tree.Text.Length.Should().BeLessThanOrEqualTo(ScreenJobs.MaxTreeCharacters);
        lines[^1].Should().Be(ScreenJobs.TreeCutLine);
        lines[^2].Should().EndWith($"[e{tree.Elements.Count}] at 50,20");
        tree.Elements.Count.Should().Be(lines.Length - 1);
    }

    [Fact]
    public void A_source_cut_at_the_node_read_limit_says_the_tree_was_cut()
    {
        var tree = PhoneTree.Write(
            Node("android.widget.Button", "Open", traits: PhoneTraits.Clickable),
            box,
            new ScreenSize(box.Width, box.Height),
            sourceTruncated: true);

        tree.Text.Should().Be($"Button \"Open\" [e1] at 50,20\n{ScreenJobs.TreeCutLine}");
    }

    #endregion

    #region Private Methods

    private static PhoneTreeText Write(PhoneNode root) => PhoneTree.Write(root, box, new ScreenSize(box.Width, box.Height));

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
