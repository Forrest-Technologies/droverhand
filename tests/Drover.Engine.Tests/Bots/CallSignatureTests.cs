namespace Drover.Engine.Tests.Bots;

public sealed class CallSignatureTests
{
    #region Private Fields

    private const string Secret = "a test secret kept outside the delivery";

    private static readonly DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1_800_000_000);

    private static readonly RoutineCallAuth bodyAuth = new(
        Scheme: "hmac_sha256",
        SignatureHeader: "X-Signature",
        Prefix: "sha256=",
        Encoding: "hex",
        SignedContent: "body",
        DeliveryIdHeader: "X-Delivery",
        EventHeader: "X-Event");

    #endregion

    #region Tests

    [Fact]
    public void A_signature_verifies_the_exact_raw_bytes_and_not_reserialized_json()
    {
        var body = "{ \"action\": \"opened\" }"u8.ToArray();
        var reserialized = "{\"action\":\"opened\"}"u8.ToArray();
        var headers = Headers(
            ("X-Signature", $"sha256={HexSignature(Secret, body)}"),
            ("X-Delivery", "delivery-41"),
            ("X-Event", "issues"));

        var verified = CallSignature.Verify(bodyAuth, Secret, body, headers, now);
        var changed = CallSignature.Verify(bodyAuth, Secret, body.Concat([(byte)' ']).ToArray(), headers, now);
        var normalized = CallSignature.Verify(bodyAuth, Secret, reserialized, headers, now);

        verified.Verified.Should().BeTrue();
        verified.DeliveryId.Should().Be("delivery-41");
        verified.EventKind.Should().Be("issues");
        changed.Refusal.Should().Be(CallSignature.SignatureMismatch);
        normalized.Refusal.Should().Be(CallSignature.SignatureMismatch);
    }

    [Fact]
    public void Any_one_of_several_prefixed_signatures_may_match()
    {
        var body = "one delivery"u8.ToArray();
        var valid = HexSignature(Secret, body);
        var headers = Headers(("X-Signature", $"v1={new string('0', 64)}, v1={valid}, v1=not-hex"));
        var auth = bodyAuth with { Prefix = "v1=", DeliveryIdHeader = null, EventHeader = null };

        var result = CallSignature.Verify(auth, Secret, body, headers, now);

        result.Verified.Should().BeTrue();
        result.DeliveryId.Should().Be(Convert.ToHexStringLower(SHA256.HashData(body)));
        result.AuthenticatedContentId.Should().Be(result.DeliveryId);
    }

    [Fact]
    public void A_standard_signature_covers_id_timestamp_and_body_and_holds_to_its_timestamp_window()
    {
        var key = "a deterministic standard key"u8.ToArray();
        var secret = $"whsec_{Convert.ToBase64String(key)}";
        var body = "{\"type\":\"event\"}"u8.ToArray();
        var id = "message-82";
        var timestamp = now.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture);
        var signed = Encoding.UTF8.GetBytes($"{id}.{timestamp}.").Concat(body).ToArray();
        var signature = Convert.ToBase64String(HMACSHA256.HashData(key, signed));
        var headers = Headers(
            ("webhook-signature", $"v1,{Convert.ToBase64String(new byte[32])} v1,{signature}"),
            ("webhook-id", id),
            ("webhook-timestamp", timestamp));
        var auth = new RoutineCallAuth(
            PresetId: "standard_webhooks",
            Scheme: "hmac_sha256",
            SignatureHeader: "webhook-signature",
            Prefix: "v1,",
            Encoding: "base64",
            SignedContent: "id.timestamp.body",
            TimestampHeader: "webhook-timestamp",
            ToleranceSeconds: 300,
            DeliveryIdHeader: "webhook-id");

        CallSignature.Verify(auth, secret, body, headers, now.AddSeconds(300)).Verified.Should().BeTrue();
        CallSignature.Verify(auth, secret, body, headers, now.AddSeconds(-300)).Verified.Should().BeTrue();
        CallSignature.Verify(auth, secret, body, headers, now.AddSeconds(301)).Refusal
            .Should().Be(CallSignature.TimestampTooOld);
        CallSignature.Verify(auth, secret, body, headers, now.AddSeconds(-301)).Refusal
            .Should().Be(CallSignature.TimestampTooOld);
    }

    [Fact]
    public void A_delivery_recorded_from_the_standard_reference_sender_verifies()
    {
        var key = SHA256.HashData(Encoding.UTF8.GetBytes("DroverHand Standard Webhooks recorded fixture"));
        var secret = $"whsec_{Convert.ToBase64String(key)}";
        var body = """{"action":"opened","repository":{"full_name":"acme/api"}}"""u8.ToArray();
        var headers = Headers(
            ("webhook-signature", "v1,w9PhOdO2MAkBhHPo9ml8zHFU+ZfFPcQZbUXI0IEF88Q="),
            ("webhook-id", "msg_recorded_493"),
            ("webhook-timestamp", "1800000000"));
        var auth = CallPresets.All.Single(preset => preset.Id == CallPresets.Standard).Auth;

        var result = CallSignature.Verify(auth, secret, body, headers, now);
        var changed = CallSignature.Verify(auth, secret, body.Concat([(byte)' ']).ToArray(), headers, now);

        result.Verified.Should().BeTrue();
        result.DeliveryId.Should().Be("msg_recorded_493");
        changed.Refusal.Should().Be(CallSignature.SignatureMismatch);
    }

    [Fact]
    public void Missing_and_malformed_headers_fail_closed()
    {
        var body = "body"u8.ToArray();
        var missing = CallSignature.Verify(bodyAuth, Secret, body, Headers(), now);
        var malformed = CallSignature.Verify(
            bodyAuth,
            Secret,
            body,
            Headers(("X-Signature", "sha256=not-hex")),
            now);

        missing.Refusal.Should().Be(CallSignature.SignatureMissing);
        malformed.Refusal.Should().Be(CallSignature.SignatureMismatch);
    }

    [Fact]
    public void A_long_delivery_id_is_stored_as_its_own_hash()
    {
        var body = "same body"u8.ToArray();
        var delivery = new string('d', FieldLimits.HeaderName + 1);
        var headers = Headers(
            ("X-Signature", $"sha256={HexSignature(Secret, body)}"),
            ("X-Delivery", delivery));

        var result = CallSignature.Verify(bodyAuth, Secret, body, headers, now);

        result.DeliveryId.Should().Be(Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(delivery))));
    }

    #endregion

    #region Private Methods

    private static string HexSignature(string secret, ReadOnlySpan<byte> body) =>
        Convert.ToHexStringLower(HMACSHA256.HashData(Encoding.UTF8.GetBytes(secret), body));

    private static Func<string, string?> Headers(params (string Name, string Value)[] values)
    {
        var headers = values.ToDictionary(item => item.Name, item => item.Value, StringComparer.OrdinalIgnoreCase);
        return name => headers.GetValueOrDefault(name);
    }

    #endregion
}
