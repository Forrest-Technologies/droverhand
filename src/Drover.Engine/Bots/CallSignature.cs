namespace Drover.Engine.Bots;

/// <summary>The verified identity of one signed call, or the reason it was refused.</summary>
public sealed record CallSignatureResult(string? DeliveryId, string? EventKind, string? Refusal)
{
    #region Properties

    /// <summary>The SHA-256 of the content covered by the verified signature.</summary>
    public string? AuthenticatedContentId { get; init; }

    public bool Verified => Refusal is null;

    #endregion
}


/// <summary>Verifies a signed call over the exact bytes received from its sender.</summary>
public static class CallSignature
{
    #region Constants

    public const string SignatureMismatch =
        "The signature did not match. Check that the secret at the provider is the one saved here.";

    public const string TimestampTooOld = "The delivery's timestamp was too old.";

    public const string SignatureMissing = "The signature header was missing.";

    private const string HmacSha256 = "hmac_sha256";

    #endregion

    #region Public Methods

    public static CallSignatureResult Verify(
        RoutineCallAuth auth, string secret, ReadOnlyMemory<byte> body, Func<string, string?> header, DateTimeOffset now)
    {
        var (prepared, refusal) = Prepare(auth, header, now);
        return prepared is null ? Refused(refusal!) : Verify(auth, secret, body, prepared);
    }

    internal static (PreparedCallSignature? Prepared, string? Refusal) Prepare(
        RoutineCallAuth auth, Func<string, string?> header, DateTimeOffset now)
    {
        if (string.IsNullOrWhiteSpace(auth.SignatureHeader))
        {
            return (null, SignatureMissing);
        }

        var signatureHeader = ReadHeader(auth.SignatureHeader, header);

        if (signatureHeader is null)
        {
            return (null, SignatureMissing);
        }

        var timestamp = ReadTimestamp(auth, header);

        if (auth.TimestampHeader is not null && timestamp is null)
        {
            return (null, TimestampTooOld);
        }

        if (timestamp is { Moment: { } moment }
            && auth.ToleranceSeconds is { } tolerance
            && (tolerance < 0 || Math.Abs((now - moment).TotalSeconds) > tolerance))
        {
            return (null, TimestampTooOld);
        }

        var deliveryId = ReadHeader(auth.DeliveryIdHeader, header);
        var signatures = ReadSignatures(signatureHeader, auth.Prefix ?? string.Empty, auth.Encoding);
        if (signatures.Count == 0 || auth.Scheme != HmacSha256
            || (auth.SignedContent != "body" && (auth.SignedContent != "id.timestamp.body" || deliveryId is null || timestamp is null)))
        {
            return (null, SignatureMismatch);
        }

        return (new(deliveryId, ReadHeader(auth.EventHeader, header), timestamp?.Text, signatures), null);
    }

    internal static CallSignatureResult Verify(
        RoutineCallAuth auth, string secret, ReadOnlyMemory<byte> body, PreparedCallSignature prepared)
    {
        var signed = BuildSignedContent(auth, prepared.DeliveryId, prepared.Timestamp, body);
        var key = ReadKey(auth, secret);
        if (signed is not { } authenticated || key is null)
        {
            return Refused(SignatureMismatch);
        }

        var expected = HMACSHA256.HashData(key, authenticated.Span);
        var matches = false;
        foreach (var signature in prepared.Signatures)
        {
            matches |= CryptographicOperations.FixedTimeEquals(expected, signature);
        }

        if (!matches)
        {
            return Refused(SignatureMismatch);
        }

        return new CallSignatureResult(
            DeliveryId(prepared.DeliveryId, authenticated.Span),
            prepared.EventKind,
            null)
        {
            AuthenticatedContentId = Convert.ToHexStringLower(SHA256.HashData(authenticated.Span)),
        };
    }

    #endregion

    #region Signed Content

    private static ReadOnlyMemory<byte>? BuildSignedContent(
        RoutineCallAuth auth,
        string? deliveryId,
        string? timestamp,
        ReadOnlyMemory<byte> body)
    {
        if (auth.SignedContent is "body")
        {
            return body;
        }

        if (auth.SignedContent is not "id.timestamp.body"
            || string.IsNullOrEmpty(deliveryId)
            || string.IsNullOrEmpty(timestamp))
        {
            return null;
        }

        var prefix = Encoding.UTF8.GetBytes($"{deliveryId}.{timestamp}.");
        var signed = new byte[prefix.Length + body.Length];
        prefix.CopyTo(signed, 0);
        body.Span.CopyTo(signed.AsSpan(prefix.Length));
        return signed;
    }

    private static byte[]? ReadKey(RoutineCallAuth auth, string secret)
    {
        if (auth.KeyEncoding is null or CallPresets.Utf8Key)
        {
            return Encoding.UTF8.GetBytes(secret);
        }

        if (auth.KeyEncoding != CallPresets.PrefixedBase64Key || !secret.StartsWith("whsec_", StringComparison.Ordinal))
        {
            return null;
        }

        var decoded = new byte[secret.Length];
        return Convert.TryFromBase64Chars(secret.AsSpan("whsec_".Length), decoded, out var length) && length > 0
            ? decoded[..length]
            : null;
    }

    #endregion

    #region Header Values

    private static (string Text, DateTimeOffset Moment)? ReadTimestamp(
        RoutineCallAuth auth,
        Func<string, string?> header)
    {
        if (auth.TimestampHeader is null)
        {
            return null;
        }

        var text = ReadHeader(auth.TimestampHeader, header);

        return long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var seconds)
            && seconds >= DateTimeOffset.MinValue.ToUnixTimeSeconds() && seconds <= DateTimeOffset.MaxValue.ToUnixTimeSeconds()
            ? (text!, DateTimeOffset.FromUnixTimeSeconds(seconds))
            : null;
    }

    private static string? ReadHeader(string? name, Func<string, string?> header)
    {
        var value = name is null ? null : header(name);
        return string.IsNullOrWhiteSpace(value) ? null : value.Trim();
    }

    private static List<byte[]> ReadSignatures(string value, string prefix, string? encoding)
    {
        List<byte[]> signatures = [];

        foreach (var candidate in DigestTexts(value, prefix))
        {
            if (Decode(candidate, encoding) is { Length: SHA256.HashSizeInBytes } decoded)
            {
                signatures.Add(decoded);
            }
        }

        return signatures;
    }

    private static List<string> DigestTexts(string value, string prefix)
    {
        if (prefix.Length is 0)
        {
            return
            [
                .. value.Split(
                    [',', ' ', '\t'],
                    StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
            ];
        }

        List<string> digests = [];
        var searchFrom = 0;

        while (value.IndexOf(prefix, searchFrom, StringComparison.Ordinal) is var found && found >= 0)
        {
            searchFrom = found + prefix.Length;

            if (found > 0 && value[found - 1] is not (',' or ' ' or '\t'))
            {
                continue;
            }

            var end = searchFrom;

            while (end < value.Length && value[end] is not (',' or ' ' or '\t'))
            {
                end += 1;
            }

            if (end > searchFrom)
            {
                digests.Add(value[searchFrom..end]);
            }
        }

        return digests;
    }

    private static byte[]? Decode(string value, string? encoding)
    {
        var digest = new byte[SHA256.HashSizeInBytes];
        var decoded = encoding switch
        {
            "hex" => Convert.FromHexString(value, digest, out _, out var bytes) is OperationStatus.Done && bytes == digest.Length,
            "base64" => Convert.TryFromBase64Chars(value, digest, out var bytes) && bytes == digest.Length,
            _ => false,
        };
        return decoded ? digest : null;
    }

    #endregion

    #region Delivery Identity

    private static string DeliveryId(string? supplied, ReadOnlySpan<byte> signed)
    {
        if (string.IsNullOrEmpty(supplied))
        {
            return Convert.ToHexStringLower(SHA256.HashData(signed));
        }

        return supplied.Length > FieldLimits.HeaderName
            ? Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(supplied)))
            : supplied;
    }

    private static CallSignatureResult Refused(string reason) => new(null, null, reason);

    #endregion
}

internal sealed record PreparedCallSignature(
    string? DeliveryId, string? EventKind, string? Timestamp, IReadOnlyList<byte[]> Signatures);
