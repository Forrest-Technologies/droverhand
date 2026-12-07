namespace Drover.Adapters.Bland;

public static class ServiceCollectionExtensions
{
    #region Public Methods

    /// <summary>
    /// Registers Bland as the phone caller a space can connect. The one named client has no timeout and no retry of
    /// its own: a call is answered once, inside the caller's own cancellation, and the server puts the checked
    /// outbound handler on the client.
    /// </summary>
    public static IServiceCollection AddBlandPhoneCaller(this IServiceCollection services)
    {
        services.AddHttpClient(BlandPhoneCallerProvider.HttpClientName, client => client.Timeout = Timeout.InfiniteTimeSpan);
        services.AddSingleton<IPhoneCallerProvider, BlandPhoneCallerProvider>();
        return services;
    }

    #endregion
}
