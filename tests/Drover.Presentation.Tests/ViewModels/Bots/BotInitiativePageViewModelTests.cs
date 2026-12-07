namespace Drover.Presentation.Tests.ViewModels.Bots;

public sealed class BotInitiativePageViewModelTests
{
    #region Loading

    [Fact]
    public async Task A_bot_page_loads_the_persons_initiative_screen()
    {
        using var bench = new ChatBench();
        var bot = new BotSummary(
            Guid.Parse("0196f1a0-0000-7000-8000-000000000004"),
            "Marshal",
            "marshal",
            "Sample instructions",
            Guid.Empty,
            "sample-model",
            "active");
        bench.Server.Answer("GET", $"{ChatBench.Space}/bots/{bot.Id}", bot);
        var page = bench.Make<BotInitiativePageViewModel>();

        await page.Open(bot.Id);

        page.State.Should().Be(BotInitiativePageState.Ready);
        page.Bot.Should().Be(bot);
        page.Heading.Should().Be("Initiative for Marshal");
        page.BackAddress.Should().Be(Addresses.Talk(bot.Id));
    }

    #endregion
}
