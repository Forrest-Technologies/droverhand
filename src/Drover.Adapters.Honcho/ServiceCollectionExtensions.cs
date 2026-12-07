namespace Drover.Adapters.Honcho;

public static class ServiceCollectionExtensions
{
    #region Public Methods

    public static IHttpClientBuilder AddHonchoMemory(
        this IServiceCollection services,
        Action<HonchoOptions> configure)
    {
        services.AddOptions<HonchoOptions>()
            .Configure(configure)
            .Validate(options => HonchoOptions.IsBaseUrl(options.BaseUrl),
                $"{HonchoOptions.Section}:BaseUrl must be an absolute HTTP or HTTPS address without credentials, a query, or a fragment.")
            .Validate(options => options.ApiKey?.Any(char.IsControl) != true,
                $"{HonchoOptions.Section}:ApiKey must not contain control characters.")
            .Validate(options => options.RequestTimeoutSeconds is > 0 and <= 600,
                $"{HonchoOptions.Section}:RequestTimeoutSeconds must be between 1 and 600.")
            .Validate(options => options.MaxResponseBytes > 0,
                $"{HonchoOptions.Section}:MaxResponseBytes must be greater than zero.")
            .ValidateOnStart();

        services.AddSingleton<IMemoryProvider, HonchoMemoryProvider>();

        return services.AddHttpClient(HonchoMemoryProvider.HttpClientName, client =>
            client.Timeout = Timeout.InfiniteTimeSpan)
            .RemoveAllLoggers();
    }

    #endregion
}
