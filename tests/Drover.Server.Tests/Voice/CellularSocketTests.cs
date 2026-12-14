namespace Drover.Server.Tests;

public sealed class CellularSocketTests(PostgresServer postgres) : VoiceTestBase(postgres)
{
    #region Tests

    [Fact]
    public async Task One_paired_phone_exchanges_audio_only_after_reservation_and_active_confirmation()
    {
        var owner = await SeedPerson("cellular-call");
        var member = await SignIn(owner.Email, owner.Password);
        var seeded = await SeedBotWithSpeech(member, owner.SpaceId, owner.UserId);
        var pairing = await Read<ConnectorPairingResponse>(await member.Post($"{Space(owner.SpaceId)}/connectors/pairing"));
        using var phone = NewOutsideClient();
        using var paired = await phone.PostAsJsonAsync("/api/connector/pair",
            new PairConnectorRequest(pairing.Code, "Test phone", "android", "1.0.0"), Token);
        var credential = await Read<JsonElement>(paired);
        var access = credential.GetProperty("accessToken").GetString();
        phone.DefaultRequestHeaders.Authorization = new("Bearer", access);
        var grant = Services.GetRequiredService<IConfiguration>().GetSection("Drover:Cellular");
        grant["SpaceId"] = owner.SpaceId.ToString();
        grant["UserId"] = owner.UserId.ToString();
        grant["ConnectorId"] = credential.GetProperty("connectorId").GetGuid().ToString();
        grant["ConnectionId"] = seeded.Connection.Id.ToString();
        grant["RequestId"] = Guid.CreateVersion7().ToString();
        grant["Model"] = "realtime-1";
        grant["Voice"] = "verse";
        grant["VerifiedBuild"] = "fixture";
        grant["Destination"] = "+12025550123";
        grant["Ledger"] = KeyRingPath;
        grant["ExpiresAt"] = Time.GetUtcNow().AddMinutes(5).ToString("O");
        grant["Enabled"] = "true";

        var offer = await Read<CellularOffer>(await phone.GetAsync("/api/connector/cellular/v1/offer", Token));
        var sockets = NewSocketClient();
        sockets.ConfigureRequest = request => request.Headers.Authorization = $"Bearer {access}";
        using var socket = await sockets.ConnectAsync(new Uri("wss://localhost/api/connector/cellular/v1/media"), Token);
        await socket.SendAsync(JsonSerializer.SerializeToUtf8Bytes(offer, Json), WebSocketMessageType.Text, true, Token);
        (await NextAudio(socket)).Should().Equal(2);
        Speech.Calls.Should().BeEmpty();
        await socket.SendAsync(new byte[] { 3 }, WebSocketMessageType.Binary, true, Token);
        (await NextAudio(socket)).Should().Equal(4);
        var call = Speech.Calls.Single();
        call.Options.Voice.Should().Be("verse");
        var inbound = new byte[CellularMedia.FrameBytes];
        inbound[100] = 42;
        await socket.SendAsync(inbound, WebSocketMessageType.Binary, true, Token);
        (await call.Heard.ReadAsync(Token).AsTask().WaitAsync(Patience, Token)).Should().Equal(inbound);
        var outbound = new byte[CellularMedia.FrameBytes];
        outbound[200] = 97;
        call.Does(new RealtimeAudioOut(outbound));
        (await NextAudio(socket)).Should().Equal(outbound);
        await socket.CloseOutputAsync(WebSocketCloseStatus.NormalClosure, null, Token);
        Logs.AllText().Should().NotContain(offer.Destination);
    }

    #endregion
}
