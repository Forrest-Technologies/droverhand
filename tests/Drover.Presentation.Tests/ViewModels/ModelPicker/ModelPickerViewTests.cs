namespace Drover.Presentation.Tests.ViewModels.ModelPicker;

/// <summary>
/// What can be checked of the picker's drawing in its source: it draws the view model's page and never every model,
/// has no control that asks the person to show or load more, gives the bot editor one trigger for the model, and
/// draws its stars in the cut style of the set. The behavior itself is the view model's and is proved in part 1's tests.
/// </summary>
public sealed partial class ModelPickerViewTests
{
    #region Private Fields

    private static readonly string[] curves = ["C", "c", "S", "s", "Q", "q", "T", "t", "A", "a"];

    #endregion

    #region Public Methods

    [Fact]
    public void The_model_picker_draws_its_page_and_never_every_model()
    {
        var list = Repository.NativeFiles(".cs").Single(file => file.Path == "Chat/ModelPickerList.cs").Text;

        list.Should().Contain("model.Shown", "the list draws the page of the view model's ListWindow");
        list.Should().NotContain("model.TotalCount", "how many models there are is not a number of rows to draw");
        list.Should().Contain("model.ReachedStart()").And.Contain("model.ReachedEnd()", "the page grows as the reader nears either end");
        list.Should().Contain("model.ShowingFrom(", "the view says which line is first in view");
    }

    [Fact]
    public void The_model_picker_has_no_show_more_or_load_more_control()
    {
        var files = Repository.NativeFiles(".cs")
            .Where(file => Path.GetFileName(file.Path).StartsWith("ModelPicker", StringComparison.Ordinal)
                || file.Path is "Controls/SearchBox.cs" or "Pages/Bots/Parts/ModelTrigger.cs" or "Pages/Bots/Parts/ModelSectionView.cs")
            .Concat(Repository.PresentationFiles(".cs").Where(file => file.Path.StartsWith("ViewModels/ModelPicker/", StringComparison.Ordinal)))
            .ToList();

        files.Select(file => file.Path).Should().Contain(["Chat/ModelPickerList.cs", "Chat/ModelPickerView.cs", "ViewModels/ModelPicker/ModelPickerViewModel.cs"]);
        files.Where(file => MoreWords().IsMatch(file.Text)).Select(file => file.Path).Should().BeEmpty(
            "the list grows as it is scrolled, so there is no show more or load more control, string or label");
    }

    [Fact]
    public void The_bot_editor_model_section_has_one_model_trigger_and_no_connection_then_model_selects()
    {
        var section = Repository.NativeFiles(".cs").Single(file => file.Path == "Pages/Bots/Parts/ModelSectionView.cs").Text;

        section.Should().Contain("ModelTrigger trigger = new()");
        section.Should().Contain("trigger.Shown(!manual)", "the trigger stands in the place of the selects");
        section.Should().Contain("connection.Shown(manual)", "the connection select comes back only for a model typed by its ID");
        section.Should().NotContain("new Select { Label = ModelSectionViewModel.ModelLabel }", "there is no select of models of one connection");
        section.Should().NotContain("ReasoningLabel").And.NotContain("WebSearchLabel").And.NotContain("SegmentedControl", "the picker holds the effort and the web search");
        Regex.Matches(section, "new Select").Should().HaveCount(2, "the connection, for a model typed by its ID, and the reader of the screen");
        section.Should().Contain("ModelSectionViewModel.ModelLabel", "the trigger is labelled Model");
    }

    [Fact]
    public void The_model_picker_star_icons_use_the_cut_style()
    {
        foreach (var name in new[] { IconName.Star, IconName.StarFilled })
        {
            var shapes = SvgParts.Read(IconShapes.For(name));

            shapes.Should().NotBeEmpty($"{name} has a shape");
            shapes.Should().AllBeOfType<SvgPath>();
            foreach (var path in shapes.Cast<SvgPath>())
            {
                var commands = Regex.Matches(path.PathData, "[A-Za-z]").Select(match => match.Value).ToList();

                commands.Should().NotContain(curves, $"{name} is drawn in straight segments");
                commands[^1].ToUpperInvariant().Should().Be("Z", $"a shape of {name} closes with a cut corner, not a round one");
            }
        }

        IconShapes.For(IconName.StarFilled).Should().StartWith(IconShapes.For(IconName.Star)[..^2], "the filled star is the outline with a second outline inside it");
    }

    #endregion

    #region Private Methods

    [GeneratedRegex("(show|load)\\s*more", RegexOptions.IgnoreCase)]
    private static partial Regex MoreWords();

    #endregion
}
