namespace Drover.Server.Tests;

/// <summary>
/// A person's starred models, end to end over real PostgreSQL: always the caller's own, idempotent, and kept when a
/// refresh removes the model.
/// </summary>
public sealed class ModelFavoriteApiTests(PostgresServer postgres) : ModelPickerTestBase(postgres)
{
    #region Tests

    [Fact]
    public async Task Model_favorites_belong_to_one_person()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asBob = await SignIn(bob.Email, bob.Password);
        var connection = await CreateConnection(asAlice, alice.SpaceId, "Alpha", "alpha-one");
        await SeedModel((alice.UserId, alice.SpaceId), connection.Id, "alpha-one", "Alpha one");
        await SeedModel((alice.UserId, alice.SpaceId), connection.Id, "alpha-two", "Alpha two");
        var path = $"{Space(alice.SpaceId)}/model-favorites";

        var first = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", true));
        var again = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", true));
        var forAlice = await StarredBy(asAlice, alice.SpaceId);
        var forBob = await StarredBy(asBob, alice.SpaceId);
        await asBob.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-two", true));
        var unstar = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", false));
        var unstarAgain = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", false));

        first.StatusCode.Should().Be(HttpStatusCode.NoContent);
        again.StatusCode.Should().Be(HttpStatusCode.NoContent, "starring a starred model is not an error");
        unstar.StatusCode.Should().Be(HttpStatusCode.NoContent);
        unstarAgain.StatusCode.Should().Be(HttpStatusCode.NoContent, "neither is unstarring one that is not");
        forAlice.Should().Equal("alpha-one");
        forBob.Should().BeEmpty("another member of the same space sees none of them");
        (await StarredBy(asAlice, alice.SpaceId)).Should().BeEmpty();
        (await StarredBy(asBob, alice.SpaceId)).Should().Equal("alpha-two");
        (await StoredFavorites(alice.UserId, alice.SpaceId)).Should().BeEmpty();
        (await StoredFavorites(bob.UserId, alice.SpaceId)).Should().Equal([(bob.UserId, "alpha-two")], "the audience is always the caller");
    }

    [Fact]
    public async Task Starring_refuses_a_connection_outside_the_space_and_a_model_with_no_name()
    {
        var alice = await SeedPerson("alice");
        var outsider = await SeedPerson("outsider");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asOutsider = await SignIn(outsider.Email, outsider.Password);
        var connection = await CreateConnection(asAlice, alice.SpaceId, "Alpha", "alpha-one");
        var elsewhere = await CreateConnection(asOutsider, outsider.SpaceId, "Elsewhere", "other-one");
        var path = $"{Space(alice.SpaceId)}/model-favorites";

        var unknown = await asAlice.Put(path, new SetModelFavoriteRequest(Guid.CreateVersion7(), "alpha-one", true));
        var anotherSpaces = await asAlice.Put(path, new SetModelFavoriteRequest(elsewhere.Id, "other-one", true));
        var unnamed = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "  ", true));
        var tooLong = await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, new string('m', 201), true));
        var signedOut = await NewClient().Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", true));

        unknown.StatusCode.Should().Be(HttpStatusCode.NotFound);
        anotherSpaces.StatusCode.Should().Be(HttpStatusCode.NotFound, "a connection of another space is not found");
        unnamed.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        tooLong.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        signedOut.StatusCode.Should().Be(HttpStatusCode.Unauthorized);
        (await StoredFavorites(alice.UserId, alice.SpaceId)).Should().BeEmpty();
        (await StoredFavorites(outsider.UserId, outsider.SpaceId)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_favorite_whose_model_a_refresh_removed_is_kept_and_not_shown()
    {
        var alice = await SeedPerson("alice");
        var asAlice = await SignIn(alice.Email, alice.Password);
        var connection = await CreateConnection(asAlice, alice.SpaceId, "Alpha", "alpha-one");
        await SeedModel((alice.UserId, alice.SpaceId), connection.Id, "alpha-two", "Alpha two");
        await asAlice.Put($"{Space(alice.SpaceId)}/model-favorites", new SetModelFavoriteRequest(connection.Id, "alpha-two", true));

        await InSpace((alice.UserId, alice.SpaceId), async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelCatalog.Remove(await db.ModelCatalog.SingleAsync(row => row.Model == "alpha-two", Token));
        });
        var listed = await GetFor<ModelChoices>(asAlice, $"{Space(alice.SpaceId)}/models");

        listed.Models.Should().NotContain(option => option.Model == "alpha-two");
        (await StoredFavorites(alice.UserId, alice.SpaceId)).Should().Equal([(alice.UserId, "alpha-two")], "the row stays");
    }

    [Fact]
    public async Task Removing_a_connection_removes_its_favorites()
    {
        var alice = await SeedPerson("alice");
        var bob = await SeedMember(alice.SpaceId, "bob", MembershipRole.Member);
        var asAlice = await SignIn(alice.Email, alice.Password);
        var asBob = await SignIn(bob.Email, bob.Password);
        var connection = await CreateConnection(asAlice, alice.SpaceId, "Alpha", "alpha-one");
        var path = $"{Space(alice.SpaceId)}/model-favorites";
        await asAlice.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", true));
        await asBob.Put(path, new SetModelFavoriteRequest(connection.Id, "alpha-one", true));
        (await StoredFavorites(alice.UserId, alice.SpaceId)).Should().Equal([(alice.UserId, "alpha-one")]);
        (await StoredFavorites(bob.UserId, alice.SpaceId)).Should().Equal([(bob.UserId, "alpha-one")]);

        await InSpace((alice.UserId, alice.SpaceId), async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            db.ModelConnections.Remove(await db.ModelConnections.SingleAsync(row => row.Id == connection.Id, Token));
        });

        (await StoredFavorites(alice.UserId, alice.SpaceId)).Should().BeEmpty("the first person's favorites went with the connection");
        (await StoredFavorites(bob.UserId, alice.SpaceId)).Should().BeEmpty("so did the second person's");
    }

    #endregion

    #region Private Methods

    private static async Task<List<string>> StarredBy(ApiClient client, Guid spaceId) =>
        [.. (await GetFor<ModelChoices>(client, $"{Space(spaceId)}/models")).Models
            .Where(option => option.Favorite)
            .Select(option => option.Model)];

    // Read inside the person's own transaction, as the person: the policy shows them their rows and nobody else's.
    private async Task<List<(Guid UserId, string Model)>> StoredFavorites(Guid userId, Guid spaceId)
    {
        List<(Guid, string)> rows = [];
        await InSpace((userId, spaceId), async services =>
            rows = [.. (await services.GetRequiredService<DroverDbContext>().ModelFavorites
                .AsNoTracking()
                .OrderBy(row => row.Model)
                .ToListAsync(Token)).Select(row => (row.AudienceUserId, row.Model))]);
        return rows;
    }

    #endregion
}
