namespace Drover.Domain.Phone;

/// <summary>
/// Rules for the one thing a phone call must never get wrong: the number. <see cref="IsValidE164"/> is the format
/// check every adapter applies before asking its provider to dial. <see cref="IsEmergencyOrPremiumRate"/> is the
/// refusal the domain applies before any provider is asked at all: emergency numbers are refused with or without a
/// country code, and so are the well-known premium-rate ranges, because a bot must never reach either. A refusal is
/// not a validation failure of the caller's input; it is a number that must not be dialed, so it surfaces as
/// <see cref="PhoneCallerFailure.Refused"/>, never as a call.
///
/// The premium-rate table names the well-known ranges (900/976 in North America, 09xx in the United Kingdom and
/// elsewhere, and their equivalents). It is a floor, not a registry: it is meant to catch the numbers people mean
/// when they say "premium rate", and it grows as ranges are reported.
/// </summary>
public static class PhoneNumberRules
{
    #region Private Fields

    private static readonly string[] emergencyNumbers = ["000", "110", "112", "911", "999"];

    private static readonly (string CountryCode, string[] Prefixes)[] premiumRateRanges =
    [
        ("1", ["900", "976"]), // United States and Canada: 900 service, and 976 before it
        ("31", ["900"]), // Netherlands: 0900
        ("33", ["89"]), // France: 089x
        ("34", ["806", "807", "905"]), // Spain: 806, 807 and 905
        ("39", ["899"]), // Italy: 0899
        ("41", ["900", "901", "906"]), // Switzerland: 090x
        ("43", ["900", "901", "930", "939"]), // Austria: 0900, 0901, 0930, 0939
        ("44", ["9"]), // United Kingdom: every 09xx number
        ("45", ["900"]), // Denmark: 0900
        ("46", ["900", "939", "944"]), // Sweden: 0900, 0939, 0944
        ("49", ["900"]), // Germany: 0900
        ("61", ["190"]), // Australia: 1900, 1901, 1902
        ("64", ["900"]), // New Zealand: 0900
        ("81", ["990"]), // Japan: 0990
        ("82", ["60"]), // Korea: 060
        ("353", ["1550", "1553", "1590"]), // Ireland: 1550, 1553, 1590
    ];

    /// <summary>
    /// The premium prefixes long enough to recognize without a country code, for national forms with a trunk 0.
    /// </summary>
    private static readonly string[] nationalPremiumPrefixes =
    [
        .. premiumRateRanges
            .SelectMany(range => range.Prefixes)
            .Where(prefix => prefix.Length >= 3)
            .Distinct(StringComparer.Ordinal),
    ];

    #endregion

    #region Public Methods

    /// <summary>
    /// True when <paramref name="number"/> is E.164: a plus sign, then 7 to 15 ASCII digits, the first of them 1 to 9.
    /// </summary>
    public static bool IsValidE164(string? number)
    {
        if (number is null || number.Length < 8 || number.Length > 16 || number[0] != '+')
        {
            return false;
        }

        for (var index = 1; index < number.Length; index++)
        {
            if (number[index] is < '0' or > '9')
            {
                return false;
            }
        }

        return number[1] != '0';
    }

    /// <summary>
    /// True when <paramref name="number"/> must not be dialed: an emergency number with or without a country code,
    /// or a number in a known premium-rate range. A number that is not well formed enough to tell is false here and
    /// is rejected by <see cref="IsValidE164"/> instead. The national forms (a leading trunk 0, bare premium ranges)
    /// are recognized only on a number written without a country code; the <c>+</c> form is judged against the
    /// country-code table instead, because a national prefix can start with the digits of a foreign country code.
    /// </summary>
    public static bool IsEmergencyOrPremiumRate(string? number)
    {
        var parsed = Digits(number);
        if (parsed is null)
        {
            return false;
        }

        var (digits, international) = parsed.Value;

        if (emergencyNumbers.Contains(digits, StringComparer.Ordinal))
        {
            return true;
        }

        for (var length = 1; length <= 3 && length < digits.Length; length++)
        {
            if (emergencyNumbers.Contains(digits[length..], StringComparer.Ordinal))
            {
                return true;
            }
        }

        // In North America, 976 can be the exchange immediately after the area code.
        if (digits.Length == 11 && digits[0] == '1' && digits.AsSpan(4, 3).SequenceEqual("976"))
        {
            return true;
        }

        foreach (var (countryCode, prefixes) in premiumRateRanges)
        {
            if (digits.StartsWith(countryCode, StringComparison.Ordinal)
                && prefixes.Any(prefix => digits[countryCode.Length..].StartsWith(prefix, StringComparison.Ordinal)))
            {
                return true;
            }
        }

        if (international)
        {
            return false;
        }

        var national = digits.StartsWith('0') && digits.Length > 1 ? digits[1..] : digits;
        return nationalPremiumPrefixes.Any(prefix => national.StartsWith(prefix, StringComparison.Ordinal))
            || emergencyNumbers.Contains(national, StringComparer.Ordinal);
    }

    /// <summary>The failure that stops <paramref name="number"/> being dialed, or null when it may be dialed.</summary>
    public static PhoneCallerFailure? Refusal(string? number)
    {
        if (IsEmergencyOrPremiumRate(number))
        {
            return PhoneCallerFailure.Refused;
        }

        return IsValidE164(number) ? null : PhoneCallerFailure.InvalidNumber;
    }

    /// <summary>Throws <see cref="PhoneCallerException"/> unless <paramref name="number"/> may be dialed.</summary>
    public static void EnsureCallable(string? number)
    {
        switch (Refusal(number))
        {
            case PhoneCallerFailure.Refused:
                throw new PhoneCallerException(
                    PhoneCallerFailure.Refused,
                    "That number is an emergency or premium-rate number, and DroverHand does not dial it.");
            case PhoneCallerFailure.InvalidNumber:
                throw new PhoneCallerException(
                    PhoneCallerFailure.InvalidNumber,
                    "That is not a phone number DroverHand can dial. Numbers are E.164.");
            default:
                break;
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// The digits of a number with formatting removed: spaces, dashes, parentheses and dots are ignored. A leading
    /// + is dropped, and so is a 00 right after it. The result says whether the number carried that leading +,
    /// which decides whether the national-form rules apply. Null when anything else is left, which means the number
    /// is not readable as digits.
    /// </summary>
    private static (string Digits, bool International)? Digits(string? number)
    {
        if (string.IsNullOrWhiteSpace(number))
        {
            return null;
        }

        var builder = new StringBuilder(number.Length);
        foreach (var ch in number)
        {
            if (ch is ' ' or '-' or '(' or ')' or '.')
            {
                continue;
            }

            builder.Append(ch);
        }

        var digits = builder.ToString();
        var international = digits.StartsWith('+', StringComparison.Ordinal);
        if (international)
        {
            digits = digits[1..];
            if (digits.StartsWith("00", StringComparison.Ordinal))
            {
                digits = digits[2..];
            }
        }

        foreach (var ch in digits)
        {
            if (ch is < '0' or > '9')
            {
                return null;
            }
        }

        return digits.Length == 0 ? null : (digits, international);
    }

    #endregion
}
