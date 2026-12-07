namespace Drover.Adapters.OpenAICompatible;

/// <summary>
/// What the Poe sign-in reads, under <c>Drover:Models:SignIn:poe_signin</c>. Every literal the flow needs is here and
/// nowhere else in code, so following a change of the provider needs no release. There is no client secret.
/// Source (read 2026-12-01): https://creator.poe.com/docs/external-applications/sign-in-with-poe. An app is registered
/// at <c>https://poe.com/api/clients</c>. The authorization address is <c>https://poe.com/oauth/authorize</c> with
/// <c>client_id</c>, <c>redirect_uri</c>, <c>response_type=code</c>, <c>scope=apikey:create</c>, an S256
/// <c>code_challenge</c> and an optional <c>state</c>. The exchange is <c>POST https://api.poe.com/token</c>, form
/// encoded, with <c>grant_type=authorization_code</c>, <c>client_id</c>, <c>code</c>, <c>redirect_uri</c> and
/// <c>code_verifier</c>, and it answers <c>api_key</c> plus <c>api_key_expires_in</c> (a number of seconds, or null
/// when the person chose no end). Localhost callbacks work on any port without being registered. Any other callback
/// must match a registered redirect exactly. Web and phone sign-in is not offered, because this server's return
/// address changes with every attempt and so cannot be registered. Chat uses <c>https://api.poe.com/v1</c> with the
/// key as a bearer.
/// No client id is shipped: the operator sets <see cref="ClientId"/> after registering their own app.
/// </summary>
public sealed class PoeSignInOptions
{
    #region Private Fields

    public const string Section = "Drover:Models:SignIn:poe_signin";

    #endregion

    #region Properties

    public Uri AuthorizeAddress { get; set; } = new("https://poe.com/oauth/authorize");

    public Uri TokenAddress { get; set; } = new("https://api.poe.com/token");

    /// <summary>Where the desktop head receives the browser's return. Only the port may vary.</summary>
    public Uri RedirectUri { get; set; } = new("http://localhost:53694/auth/callback");

    public Uri ApiAddress { get; set; } = new("https://api.poe.com/v1/");

    /// <summary>The operator's registered app. Empty until they set it. A sign-in refuses to start without one.</summary>
    public string ClientId { get; set; } = "";

    public string Scope { get; set; } = "apikey:create";

    #endregion
}
