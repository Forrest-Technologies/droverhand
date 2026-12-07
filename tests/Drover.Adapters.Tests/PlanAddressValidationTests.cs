namespace Drover.Adapters.Tests;

/// <summary>A plan's model address carries the person's bearer token, so the server refuses to start with one that is not HTTPS.</summary>
public sealed class PlanAddressValidationTests
{
    #region Public Methods

    [Theory]
    [InlineData("https://api.example.test/", true)]
    [InlineData("http://api.example.test/", false)]
    [InlineData("ftp://api.example.test/", false)]
    public void A_copilot_api_address_must_be_https(string address, bool valid)
    {
        using var provider = new ServiceCollection()
            .AddCopilotPlanProvider()
            .Configure<CopilotPlanOptions>(options => options.ApiAddress = new Uri(address))
            .BuildServiceProvider();

        var read = () => provider.GetRequiredService<IOptions<CopilotPlanOptions>>().Value;

        if (valid)
        {
            read.Should().NotThrow();
        }
        else
        {
            read.Should().Throw<OptionsValidationException>();
        }
    }

    [Theory]
    [InlineData("https://api.example.test/", "https://backend.example.test/", true)]
    [InlineData("http://api.example.test/", "https://backend.example.test/", false)]
    [InlineData("https://api.example.test/", "http://backend.example.test/", false)]
    public void Both_chatgpt_plan_api_addresses_must_be_https(string address, string codeAddress, bool valid)
    {
        using var provider = new ServiceCollection()
            .AddOpenAIPlanProvider()
            .Configure<OpenAIPlanOptions>(options =>
            {
                options.ApiAddress = new Uri(address);
                options.Code.ApiAddress = new Uri(codeAddress);
            })
            .BuildServiceProvider();

        var read = () => provider.GetRequiredService<IOptions<OpenAIPlanOptions>>().Value;

        if (valid)
        {
            read.Should().NotThrow();
        }
        else
        {
            read.Should().Throw<OptionsValidationException>();
        }
    }

    #endregion
}
