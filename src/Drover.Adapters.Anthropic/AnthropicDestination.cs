namespace Drover.Adapters.Anthropic;

/// <summary>
/// Where one Messages call goes and what it carries: the provider's fixed address and the connection's key. The key
/// always travels as <c>Authorization: Bearer</c>, never as <c>x-api-key</c>.
/// </summary>
/// <param name="Address">The base address the <c>v1/...</c> paths are added to: https://api.anthropic.com/.</param>
/// <param name="Credential">The key for this client. Never stored beyond the client.</param>
internal sealed record AnthropicDestination(Uri Address, string Credential);
