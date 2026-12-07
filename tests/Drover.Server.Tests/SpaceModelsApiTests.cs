namespace Drover.Server.Tests;

/// <summary>
/// The space's whole model list for the bot editor, end to end over real PostgreSQL: every usable model of every
/// connection with what each takes, the connections the person cannot use yet, and no cost filter.
/// </summary>
public sealed class SpaceModelsApiTests(PostgresServer postgres) : ModelPickerTestBase(postgres)
{
    #region Tests

    [Fact]
    public async Task Space_models_list_every_connection_for_the_bot_editor()
    {
        var alice = await SeedPerson("alice");
        var member = await SeedMember(alice.SpaceId, "member", MembershipRole.Member);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var alpha = await CreateConnection(asAlice, alice.SpaceId, "Alpha", "alpha-one");
        var beta = await CreateConnection(asAlice, alice.SpaceId, "Beta", "beta-default");
        var personalId = await SeedPersonalConnection(alice);
        var person = (alice.UserId, alice.SpaceId);
        await SeedModel(person, alpha.Id, "alpha-one", "Alpha one", capabilities: new ModelCapabilities
        {
            Reasoning = true,
            ReasoningEfforts = ["high", "low"],
            WebSearch = true,
        });

        // $40 a million is far over a $1 run tree: the conversation's list leaves it out, the bot editor's does not.
        await SeedModel(person, alpha.Id, "alpha-dear", "Alpha dear", new ModelPricing { InputPerMillion = 40, OutputPerMillion = 40 });
        await SeedModel(person, alpha.Id, "alpha-voice", "Alpha voice", traits: ["voice-only"]);
        await InSpace(person, async services =>
            (await services.GetRequiredService<DroverDbContext>().Spaces.SingleAsync(row => row.Id == alice.SpaceId, Token))
                .Settings = new SpaceSettings { MaxDelegationTreeCostCents = 100 });
        await asMember.Put($"{Space(alice.SpaceId)}/model-favorites", new SetModelFavoriteRequest(alpha.Id, "alpha-one", true));

        var forMember = await GetFor<ModelChoices>(asMember, $"{Space(alice.SpaceId)}/models");
        var forAlice = await GetFor<ModelChoices>(asAlice, $"{Space(alice.SpaceId)}/models");

        var one = forMember.Models.Single(option => option.Model == "alpha-one");
        one.ConnectionId.Should().Be(alpha.Id);
        one.Provider.Should().Be("Alpha");
        one.KindName.Should().Be("Scripted model");
        one.ReasoningEfforts.Should().Equal("low", "high");
        one.WebSearch.Should().BeTrue();
        one.Favorite.Should().BeTrue();
        forMember.Models.Should().Contain(option => option.Model == "alpha-dear", "there is no cost filter here");
        forMember.Models.Should().NotContain(option => option.Model == "alpha-voice", "a voice-only model is not a chat model");
        forMember.Models.Single(option => option.ConnectionId == beta.Id).Should()
            .Match<ConversationModelOption>(option => option.Model == "beta-default" && option.Name == "beta-default",
                "a connection with no catalog offers its default model");
        forMember.Models.Should().NotContain(option => option.ConnectionId == personalId);
        forMember.Unavailable.Should().ContainSingle().Which.Should().Be(new UnavailableModelConnection(
            personalId,
            "Personal provider",
            "Scripted model",
            "Sign in to Personal provider before using its models.",
            "sign-in"));
        forAlice.Models.Should().Contain(option => option.ConnectionId == personalId, "alice is signed in to it");
        forAlice.Models.Single(option => option.Model == "alpha-one").Favorite.Should().BeFalse("favorites are the caller's own");
        forAlice.Unavailable.Should().BeEmpty();
    }

    #endregion

    #region Private Methods

    private async Task<Guid> SeedPersonalConnection((string Email, string Password, Guid UserId, Guid SpaceId) person)
    {
        var connectionId = Guid.CreateVersion7();
        await InSpace((person.UserId, person.SpaceId), services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelConnections.Add(new ModelConnection
            {
                Id = connectionId,
                Name = "Personal provider",
                Kind = FakeModelSignIn.OpenKind,
                CredentialScope = CredentialScope.PerUser,
                Status = ConnectionStatus.Ready,
            });
            db.ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = "personal",
                DisplayName = "Personal",
                LastSeenAt = Time.GetUtcNow(),
            });
            db.ModelConnectionCredentials.Add(new ModelConnectionCredential
            {
                AudienceUserId = person.UserId,
                ModelConnectionId = connectionId,
                SecretId = Guid.CreateVersion7(),
                Status = ModelSignInStatus.Active,
            });
            return Task.CompletedTask;
        });
        return connectionId;
    }

    #endregion
}
