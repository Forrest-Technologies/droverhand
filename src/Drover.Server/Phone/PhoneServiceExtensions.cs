namespace Drover.Server.Phone;

public static class PhoneServiceExtensions
{
    #region Public Methods

    /// <summary>
    /// Registers the phone callers this build ships, one <see cref="IPhoneCallerProvider"/> each. The named client
    /// gets the <see cref="SpaceOutboundHandler"/>, like every model provider's, so the checked outbound handler
    /// applies the deployment's and the space's rule on private addresses to every request to the provider. The
    /// caller's key travels in the authorization header and nowhere else.
    /// </summary>
    public static IServiceCollection AddDroverPhoneCallers(this IServiceCollection services)
    {
        services.AddBlandPhoneCaller();
        services.TryAddTransient<SpaceOutboundHandler>();
        services.AddHttpClient(BlandPhoneCallerProvider.HttpClientName)
            .ConfigurePrimaryHttpMessageHandler((handler, _) => OutboundHttp.DisableRedirects(handler))
            .AddHttpMessageHandler<SpaceOutboundHandler>();
        return services;
    }

    #endregion
}
