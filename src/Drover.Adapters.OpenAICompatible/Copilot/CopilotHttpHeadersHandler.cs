namespace Drover.Adapters.OpenAICompatible;

/// <summary>Adds Copilot headers to a direct HTTP transport such as the Anthropic Messages client.</summary>
internal sealed class CopilotHttpHeadersHandler : DelegatingHandler
{
    #region Overrides

    protected override async Task<HttpResponseMessage> SendAsync(
        HttpRequestMessage request,
        CancellationToken cancellationToken)
    {
        var body = request.Content is null
            ? string.Empty
            : await request.Content.ReadAsStringAsync(cancellationToken);
        CopilotRequestHeaders.Apply(request, body);
        return await base.SendAsync(request, cancellationToken);
    }

    #endregion
}
