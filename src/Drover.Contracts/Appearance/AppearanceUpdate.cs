namespace Drover.Contracts.Appearance;

/// <summary>Only known fields may be saved. A newer server can return more fields when reading.</summary>
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed record AppearanceUpdate(
    string ThemeId,
    string Mode,
    string Accent = "theme",
    string Liveness = "trail-ticker");
