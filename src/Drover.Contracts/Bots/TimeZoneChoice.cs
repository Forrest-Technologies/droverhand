namespace Drover.Contracts.Bots;

/// <summary>
/// A time zone a routine may run in: its IANA name, and how far it is from UTC at the moment of the request, in
/// minutes, so that a client can say "UTC+1" without a time zone database of its own.
/// </summary>
public sealed record TimeZoneChoice(string Id, int OffsetMinutes);
