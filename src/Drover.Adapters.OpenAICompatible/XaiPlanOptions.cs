namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// What the xAI plan sign-in reads, under <c>Drover:Models:SignIn:xai_signin</c>. Every literal the flow needs is
/// here, so following a change of the provider needs no release. There is no client secret.
/// The device flow and its defaults are the ones #526 layer 7 names, checked on 2026-12-01: start
/// <c>POST https://auth.x.ai/oauth2/device/code</c> (form <c>client_id</c>, <c>scope</c>, <c>referrer</c>), then
/// <c>POST https://auth.x.ai/oauth2/token</c> for the device grant and for refresh. The client id and the scopes are
/// the provider's own tool's. No published statement was found that forbids this use (https://x.ai/news, 21 May 2026).
/// The operator accepts that risk by leaving the kind on. Inference is documented at <c>https://api.x.ai/v1</c> with
/// <c>Authorization: Bearer</c> (https://docs.x.ai/docs/api-reference, read 2026-12-01). Those pages describe an API
/// key. Whether a plan token is accepted at that address is unconfirmed and left to the owner's live test.
/// Whether the provider checks <see cref="Referrer"/> is also unconfirmed.
/// </summary>
public sealed class XaiPlanOptions
{
    #region Private Fields

    public const string Section = "Drover:Models:SignIn:xai_signin";

    #endregion

    #region Properties

    /// <summary>The provider's own tool's public client id. The operator can replace it.</summary>
    public string ClientId { get; set; } = "b1a00492-073a-47ea-816f-4c329264a828";

    public string Scopes { get; set; } = "openid profile email offline_access grok-cli:access api:access";

    public Uri StartAddress { get; set; } = new("https://auth.x.ai/oauth2/device/code");

    public Uri TokenAddress { get; set; } = new("https://auth.x.ai/oauth2/token");

    public Uri ApiAddress { get; set; } = new("https://api.x.ai/v1/");

    /// <summary>Sent on the device-code start. Empty sends nothing.</summary>
    public string Referrer { get; set; } = "drover";

    #endregion
}
