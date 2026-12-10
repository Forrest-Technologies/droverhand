namespace Drover.Domain.Bots;

/// <summary>Who may start an email routine by writing to its address.</summary>
public enum EmailSenderRule
{
    /// <summary>Only the addresses and domains the routine lists.</summary>
    ListedSenders,

    /// <summary>Anyone who writes to the address, because the address is the secret.</summary>
    Anyone,
}
