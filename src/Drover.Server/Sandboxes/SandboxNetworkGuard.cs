namespace Drover.Server.Sandboxes;

/// <summary>
/// The server's container is attached to each Docker sandbox's network so the egress proxy can be reached there. Its
/// other ports are on that address too, so anything that arrives on an address inside the sandbox range is dropped
/// before it is read, except the proxy's own port, which has its own listener and never reaches this pipeline. A
/// sandbox can then talk to the proxy and nothing else on the server.
/// </summary>
public sealed class SandboxNetworkGuard(RequestDelegate next, SandboxNetworkGuard.Range range, ILogger<SandboxNetworkGuard> logger)
{
    #region Public Methods

    public async Task Invoke(HttpContext context)
    {
        if (context.Connection.LocalIpAddress is { } local && range.Contains(local))
        {
            logger.LogWarning("A request to the application on a sandbox network address was dropped");
            context.Abort();

            return;
        }

        await next(context);
    }

    #endregion

    #region Nested Types

    /// <summary>The block the Docker adapter numbers its sandbox networks from.</summary>
    public sealed class Range(string block)
    {
        #region Private Fields

        private readonly System.Net.IPNetwork network = System.Net.IPNetwork.Parse(block);

        #endregion

        #region Public Methods

        public bool Contains(IPAddress address) => network.Contains(address.IsIPv4MappedToIPv6 ? address.MapToIPv4() : address);

        #endregion
    }

    #endregion
}

public static class SandboxNetworkGuardExtensions
{
    #region Public Methods

    /// <summary>Drops requests that arrive on a sandbox network address. Does nothing where no sandbox network exists.</summary>
    public static IApplicationBuilder UseSandboxNetworkGuard(this IApplicationBuilder app) =>
        app.ApplicationServices.GetService<SandboxNetworkGuard.Range>() is null ? app : app.UseMiddleware<SandboxNetworkGuard>();

    #endregion
}
