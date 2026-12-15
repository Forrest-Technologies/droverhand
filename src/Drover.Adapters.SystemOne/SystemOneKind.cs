namespace Drover.Adapters.SystemOne;

/// <summary>How a kind sends its key: in which header, and with which word before it, if any.</summary>
public sealed record SystemOneKeyHeader(string Name, string? Prefix);

/// <summary>How a kind's requests carry pictures, if they carry any.</summary>
public enum SystemOnePictureWire
{
    /// <summary>The kind is not sent pictures.</summary>
    None,

    /// <summary>
    /// A top-level <c>assets</c> map of base64 images, each under a fresh reference that the state holds as the
    /// picture's value, behind a header that opts in to images.
    /// </summary>
    Assets,

    /// <summary>A top-level <c>images</c> array of base64 images, shared by every question, in a fixed order.</summary>
    Images,
}

/// <summary>
/// One provider that serves the state-and-questions API. A kind is its address rule, its auth header, its envelope,
/// and how it takes pictures, nothing else: the request and the answer are the same wire for every kind. What each kind's provider
/// documents is recorded, with the date it was read, in docs/architecture/15-model-providers.md.
/// </summary>
public sealed record SystemOneKind
{
    #region Properties

    public required string Kind { get; init; }

    public required string DisplayName { get; init; }

    public string? DefaultModel { get; init; }

    public IReadOnlyList<string> ModelChoices { get; init; } = [];

    public string? AddressLabel { get; init; }

    public string? KeyLabel { get; init; }

    /// <summary>The address every connection of this kind uses, or null when a connection gives its own.</summary>
    public Uri? FixedAddress { get; init; }

    /// <summary>For a kind whose connections give an account: the address that account's calls go to.</summary>
    public Func<string, Uri>? AccountAddress { get; init; }

    public DecisionAddressRule AddressRule => FixedAddress is not null ? DecisionAddressRule.Fixed
        : AccountAddress is not null ? DecisionAddressRule.Account
        : DecisionAddressRule.Address;

    /// <summary>Where a request for a model goes, from the connection's address.</summary>
    public required Func<Uri, string, Uri> RequestAddress { get; init; }

    public required SystemOneKeyHeader KeyHeader { get; init; }

    /// <summary>Whether a connection of this kind needs a key. A local server may take none.</summary>
    public bool KeyRequired { get; init; } = true;

    /// <summary>Whether the answer arrives inside a <c>result</c> object, as Cloudflare's REST routes wrap theirs.</summary>
    public bool Enveloped { get; init; }

    /// <summary>The most questions one request carries. More are sent as several requests.</summary>
    public int MaxQuestionsPerRequest { get; init; } = SystemOneKinds.MaxQuestionsPerRequest;

    /// <summary>How a request of this kind carries pictures, or <see cref="SystemOnePictureWire.None"/>.</summary>
    public SystemOnePictureWire PictureWire { get; init; }

    public bool ReadsPictures => PictureWire is not SystemOnePictureWire.None;

    /// <summary>Whether the kind answers a <c>box</c> question, which says where something is in a picture.</summary>
    public bool LocatesInPictures { get; init; }

    #endregion
}

/// <summary>The kinds this adapter serves.</summary>
public static class SystemOneKinds
{
    #region Private Fields

    private static readonly SystemOneKeyHeader bearer = new("Authorization", "Bearer");

    #endregion

    #region Constants

    /// <summary>
    /// Cloudflare takes 1 to 64 questions a request, the lowest bound any provider states. The same bound keeps every
    /// other kind's requests to a size a decision model answers quickly.
    /// </summary>
    public const int MaxQuestionsPerRequest = 64;

    /// <summary>
    /// The most pictures one request carries. The picture bounds are the strictest any kind that reads pictures
    /// states (Cloudflare's), applied to every kind, so a request that one kind takes is taken by all of them.
    /// </summary>
    public const int MaxPictures = 4;

    /// <summary>The most bytes one picture may hold.</summary>
    public const int MaxPictureBytes = 4 * 1024 * 1024;

    /// <summary>The most bytes the pictures of one request may hold together.</summary>
    public const int MaxPictureBytesInAll = 8 * 1024 * 1024;

    #endregion

    #region Properties

    public static SystemOneKind TypeSafe { get; } = new()
    {
        Kind = "typesafe",
        DisplayName = "TypeSafe",
        DefaultModel = "jev-latest",
        FixedAddress = new("https://api.typesafe.ai/"),
        RequestAddress = (address, _) => Under(address, "v1/systemone"),
        KeyHeader = bearer,
        PictureWire = SystemOnePictureWire.Assets,
        LocatesInPictures = true,
    };

    /// <summary>A connection gives its account id; its address is the account's under Cloudflare's REST API.</summary>
    public static SystemOneKind CloudflareWorkersAi { get; } = new()
    {
        Kind = "cloudflare_workers_ai",
        DisplayName = "Cloudflare Workers AI",
        DefaultModel = "clef-flash",
        ModelChoices = ["clef-flash", "clef"],
        KeyLabel = "API token",
        AccountAddress = account => new($"https://api.cloudflare.com/client/v4/accounts/{Uri.EscapeDataString(account)}/"),
        RequestAddress = (address, model) => Under(address, $"ai/run/@cf/cloudflare/{Uri.EscapeDataString(model)}"),
        KeyHeader = bearer,
        Enveloped = true,
        PictureWire = SystemOnePictureWire.Images,
    };

    public static SystemOneKind OpenRouter { get; } = new()
    {
        Kind = "openrouter",
        DisplayName = "OpenRouter",
        FixedAddress = new("https://openrouter.ai/api/"),
        RequestAddress = (address, _) => Under(address, "alpha/decisions"),
        KeyHeader = bearer,
    };

    /// <summary>The address of a connection is the Foundry resource's endpoint; the model is the deployment's name.</summary>
    public static SystemOneKind MicrosoftFoundry { get; } = new()
    {
        Kind = "microsoft_foundry",
        DisplayName = "Microsoft Foundry",
        AddressLabel = "Resource address",
        RequestAddress = (address, _) => Under(address, "providers/microsoft/v1/systemone"),
        KeyHeader = new("api-key", null),
    };

    /// <summary>Any other server that speaks the API. Its address is the route itself, and a local one may take no key.</summary>
    public static SystemOneKind Compatible { get; } = new()
    {
        Kind = "systemone_compatible",
        DisplayName = "Another server that speaks this API",
        RequestAddress = (address, _) => address,
        KeyHeader = bearer,
        KeyRequired = false,
        PictureWire = SystemOnePictureWire.Images,
    };

    public static IReadOnlyList<SystemOneKind> All { get; } = [TypeSafe, CloudflareWorkersAi, OpenRouter, MicrosoftFoundry, Compatible];

    #endregion

    #region Private Methods

    // A route under the address, whether or not the address ends with a slash.
    private static Uri Under(Uri address, string route) =>
        new(address.AbsoluteUri.EndsWith('/') ? address : new Uri($"{address.AbsoluteUri}/"), route);

    #endregion
}
