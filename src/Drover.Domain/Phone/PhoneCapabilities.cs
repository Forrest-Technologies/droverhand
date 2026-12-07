namespace Drover.Domain.Phone;

/// <summary>
/// What a phone provider can do. Tools for a capability are offered only when the space has a ready connection whose
/// provider declares it.
/// </summary>
[Flags]
public enum PhoneCapabilities
{
    None = 0,
    Calls = 1,
    Sms = 2,
    Mms = 4,
}


public static class PhoneCapabilitiesExtensions
{
    #region Public Methods

    public static List<string> ToWireNames(this PhoneCapabilities capabilities)
    {
        List<string> names = [];

        if (capabilities.HasFlag(PhoneCapabilities.Calls))
        {
            names.Add("calls");
        }

        if (capabilities.HasFlag(PhoneCapabilities.Sms))
        {
            names.Add("sms");
        }

        if (capabilities.HasFlag(PhoneCapabilities.Mms))
        {
            names.Add("mms");
        }

        return names;
    }

    /// <summary>The plain-language tools a ready phone connection with <paramref name="capabilities"/> adds to a space.</summary>
    public static List<string> ToToolLabels(this PhoneCapabilities capabilities)
    {
        List<string> tools = [];

        if (capabilities.HasFlag(PhoneCapabilities.Calls))
        {
            tools.Add("Place a phone call");
            tools.Add("Check a phone call");
            tools.Add("Read a call transcript");
        }

        return tools;
    }

    #endregion
}
