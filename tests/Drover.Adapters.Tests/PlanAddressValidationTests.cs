namespace Drover.Adapters.Tests;

/// <summary>A plan's model address carries the person's bearer token, so the server refuses to start with one that is not HTTPS.</summary>
public sealed class PlanAddressValidationTests
{
    #region Public Methods

    [Theory]
    [InlineData(nameof(CopilotPlanOptions.AuthorizeAddress))]
    [InlineData(nameof(CopilotPlanOptions.DeviceCodeAddress))]
    [InlineData(nameof(CopilotPlanOptions.TokenAddress))]
    [InlineData(nameof(CopilotPlanOptions.UserAddress))]
    [InlineData(nameof(CopilotPlanOptions.CopilotTokenAddress))]
    [InlineData(nameof(CopilotPlanOptions.ApiAddress))]
    [InlineData(nameof(CopilotPlanOptions.RevokeAddress))]
    public void Every_copilot_credential_address_must_be_absolute_https(string property)
    {
        foreach (var address in new[]
        {
            new Uri("https://provider.example.test/credential"),
            new Uri("http://provider.example.test/credential"),
            new Uri("ftp://provider.example.test/credential"),
            new Uri("credential", UriKind.Relative),
        })
        {
            using var provider = new ServiceCollection()
                .AddCopilotPlanProvider()
                .Configure<CopilotPlanOptions>(options => Set(options, property, address))
                .BuildServiceProvider();
            var read = () => provider.GetRequiredService<IOptions<CopilotPlanOptions>>().Value;

            if (address.IsAbsoluteUri && address.Scheme == Uri.UriSchemeHttps)
            {
                read.Should().NotThrow();
            }
            else
            {
                read.Should().Throw<OptionsValidationException>()
                    .Which.Message.Should().Contain(property);
            }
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

    #region Private Methods

    private static void Set(CopilotPlanOptions options, string property, Uri address)
    {
        switch (property)
        {
            case nameof(CopilotPlanOptions.AuthorizeAddress):
                options.AuthorizeAddress = address;
                break;
            case nameof(CopilotPlanOptions.DeviceCodeAddress):
                options.DeviceCodeAddress = address;
                break;
            case nameof(CopilotPlanOptions.TokenAddress):
                options.TokenAddress = address;
                break;
            case nameof(CopilotPlanOptions.UserAddress):
                options.UserAddress = address;
                break;
            case nameof(CopilotPlanOptions.CopilotTokenAddress):
                options.CopilotTokenAddress = address;
                break;
            case nameof(CopilotPlanOptions.ApiAddress):
                options.ApiAddress = address;
                break;
            case nameof(CopilotPlanOptions.RevokeAddress):
                options.RevokeAddress = address;
                break;
            default:
                throw new ArgumentOutOfRangeException(nameof(property), property, "Unknown Copilot address.");
        }
    }

    #endregion
}
