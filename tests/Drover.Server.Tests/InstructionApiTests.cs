namespace Drover.Server.Tests;

/// <summary>
/// Instructions written once for every bot, through the HTTP API over real PostgreSQL: every member reads a space's
/// blocks and only owners and admins change them, text over a limit is refused with a sentence that names the limit,
/// a change is in the audit log without its text, and a person's style belongs to them alone.
/// </summary>
public sealed class InstructionApiTests(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Private Fields

    private const string HouseRules = "Sample house rule: sign every answer with the team name.";

    #endregion

    #region Overrides

    protected override void ConfigureServices(IServiceCollection services) =>
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));

    #endregion

    #region Space Instructions

    [Fact]
    public async Task A_member_reads_the_space_instructions_and_cannot_change_them_while_an_admin_can()
    {
        var owner = await SeedPerson("owner");
        var admin = await SeedMember(owner.SpaceId, "admin", MembershipRole.Admin);
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var asAdmin = await SignIn(admin.Email, admin.Password);
        var asMember = await SignIn(member.Email, member.Password);
        var route = $"{Space(owner.SpaceId)}/instructions";

        var empty = await GetFor<SpaceInstructionsResponse>(asMember, route);
        var saved = await PutFor<SpaceInstructionsResponse>(
            asAdmin,
            route,
            new SetSpaceInstructionsRequest([new(null, " House rules ", HouseRules), new(null, "Draft", "Sample draft.", Enabled: false)], " Sample default style. "));
        var denied = await asMember.Put(route, new SetSpaceInstructionsRequest([], "Changed by a member."));
        var read = await GetFor<SpaceInstructionsResponse>(asMember, route);

        empty.Should().BeEquivalentTo(new SpaceInstructionsResponse([], string.Empty));
        denied.StatusCode.Should().Be(HttpStatusCode.Forbidden);
        read.Should().BeEquivalentTo(saved);
        read.DefaultStyle.Should().Be("Sample default style.");
        read.Blocks.Select(block => (block.Name, block.Text, block.Enabled)).Should().Equal(("House rules", HouseRules, true), ("Draft", "Sample draft.", false));
        read.Blocks.Should().OnlyContain(block => block.Id != null);
    }

    [Fact]
    public async Task Saving_the_blocks_in_a_new_order_reorders_them_and_leaving_one_out_removes_it()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = $"{Space(owner.SpaceId)}/instructions";
        var first = await PutFor<SpaceInstructionsResponse>(
            client,
            route,
            new SetSpaceInstructionsRequest([new(null, "One", "Sample one."), new(null, "Two", "Sample two."), new(null, "Three", "Sample three.")]));
        var (one, two, three) = (first.Blocks[0], first.Blocks[1], first.Blocks[2]);

        var reordered = await PutFor<SpaceInstructionsResponse>(client, route, new SetSpaceInstructionsRequest([three, one with { Enabled = false }]));
        var stale = await client.Put(route, new SetSpaceInstructionsRequest([two]));

        reordered.Blocks.Select(block => (block.Id, block.Enabled)).Should().Equal((three.Id, true), (one.Id, false));
        reordered.DefaultStyle.Should().BeEmpty("a request that leaves the default style out keeps it");
        stale.StatusCode.Should().Be(HttpStatusCode.BadRequest, "a block that was removed since cannot be saved again by its id");
        (await Title(stale)).Should().Contain("Reload them");
    }

    [Fact]
    public async Task Text_over_a_limit_is_refused_with_a_message_that_names_the_limit()
    {
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = $"{Space(owner.SpaceId)}/instructions";
        var full = Enumerable.Range(0, 4).Select(index => new SpaceInstructionBlock(null, $"Block {index}", new string('a', FieldLimits.InstructionBlock))).ToList();

        var longBlock = await client.Put(route, new SetSpaceInstructionsRequest([new(null, "Long", new string('a', FieldLimits.InstructionBlock + 1))]));
        var longName = await client.Put(route, new SetSpaceInstructionsRequest([new(null, new string('n', FieldLimits.InstructionBlockName + 1), "Sample.")]));
        var tooMany = await client.Put(route, new SetSpaceInstructionsRequest([.. Enumerable.Range(0, FieldLimits.InstructionBlocks + 1).Select(index => new SpaceInstructionBlock(null, $"Block {index}", "Sample."))]));
        var tooMuch = await client.Put(route, new SetSpaceInstructionsRequest([.. full, new(null, "One more", "a")]));
        var sameName = await client.Put(route, new SetSpaceInstructionsRequest([new(null, "Rules", "Sample."), new(null, "rules", "Sample.")]));
        var longDefault = await client.Put(route, new SetSpaceInstructionsRequest(null, new string('s', FieldLimits.OutputStyle + 1)));
        var atTheLimit = await client.Put(route, new SetSpaceInstructionsRequest(full));

        longBlock.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(longBlock)).Should().Contain($"{FieldLimits.InstructionBlock} characters").And.Contain("\"Long\"");
        longName.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(longName)).Should().Contain($"{FieldLimits.InstructionBlockName} characters");
        tooMany.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(tooMany)).Should().Contain($"{FieldLimits.InstructionBlocks} blocks");
        tooMuch.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(tooMuch)).Should().Contain($"{FieldLimits.SpaceInstructions} characters");
        sameName.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(sameName)).Should().Contain("its own name");
        longDefault.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(longDefault)).Should().Contain($"{FieldLimits.OutputStyle} characters");
        atTheLimit.StatusCode.Should().Be(HttpStatusCode.OK, "text exactly at every limit is kept");
    }

    [Fact]
    public async Task A_change_to_the_space_instructions_is_in_the_audit_log_without_its_text()
    {
        const string Secret = "SAMPLE_BLOCK_TEXT_THAT_MUST_NOT_BE_AUDITED";
        const string SecretStyle = "SAMPLE_STYLE_TEXT_THAT_MUST_NOT_BE_AUDITED";
        var owner = await SeedPerson("owner");
        var client = await SignIn(owner);
        var route = $"{Space(owner.SpaceId)}/instructions";

        var saved = await PutFor<SpaceInstructionsResponse>(client, route, new SetSpaceInstructionsRequest([new(null, "House rules", Secret)], SecretStyle));
        await PutFor<SpaceInstructionsResponse>(client, route, new SetSpaceInstructionsRequest([saved.Blocks[0] with { Enabled = false }]));
        await PutFor<SpaceInstructionsResponse>(client, route, new SetSpaceInstructionsRequest([saved.Blocks[0] with { Enabled = false }]));

        var rows = await InSpace(owner.SpaceId, owner.UserId, services =>
            services.GetRequiredService<AuditRepository>().ListEntriesAbout(owner.SpaceId, Token));
        var changes = rows.Where(row => row.Action == InstructionService.ChangedAction).ToList();

        changes.Should().HaveCount(2, "a save that changes nothing records nothing");
        changes.Should().OnlyContain(row => row.TargetKind == AuditTargets.Space && row.ActorId == owner.UserId);
        foreach (var row in changes)
        {
            var raw = row.Data.GetRawText();
            raw.Should().NotContain(Secret).And.NotContain(SecretStyle);
            raw.Should().Contain("House rules").And.Contain("text_sha256");
        }
    }

    #endregion

    #region Output Style

    [Fact]
    public async Task A_persons_style_is_theirs_alone_and_blank_text_clears_it()
    {
        var owner = await SeedPerson("owner");
        var member = await SeedMember(owner.SpaceId, "member", MembershipRole.Member);
        var asOwner = await SignIn(owner);
        var asMember = await SignIn(member.Email, member.Password);
        const string Route = "/api/account/style";

        (await asOwner.Put(Route, new OutputStyleSetting(" Sample style: answer briefly. "))).StatusCode.Should().Be(HttpStatusCode.NoContent);
        var mine = await GetFor<OutputStyleSetting>(asOwner, Route);
        var theirs = await GetFor<OutputStyleSetting>(asMember, Route);
        var tooLong = await asOwner.Put(Route, new OutputStyleSetting(new string('s', FieldLimits.OutputStyle + 1)));
        var kept = await GetFor<OutputStyleSetting>(asOwner, Route);
        (await asOwner.Put(Route, new OutputStyleSetting("   "))).StatusCode.Should().Be(HttpStatusCode.NoContent);
        var cleared = await GetFor<OutputStyleSetting>(asOwner, Route);

        mine.Text.Should().Be("Sample style: answer briefly.");
        theirs.Text.Should().BeEmpty("another person's style is never shown");
        tooLong.StatusCode.Should().Be(HttpStatusCode.BadRequest);
        (await Title(tooLong)).Should().Contain($"{FieldLimits.OutputStyle} characters");
        kept.Text.Should().Be("Sample style: answer briefly.");
        cleared.Text.Should().BeEmpty();
        (await NewClient().Get(Route)).StatusCode.Should().Be(HttpStatusCode.Unauthorized);
    }

    #endregion

    #region Private Methods

    private static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    private Task<ApiClient> SignIn((string Email, string Password, Guid UserId, Guid SpaceId) person) =>
        SignIn(person.Email, person.Password);

    private async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    private async Task<T> InSpace<T>(Guid spaceId, Guid userId, Func<IServiceProvider, Task<T>> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(spaceId, userId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        var result = await work(scope.ServiceProvider);
        await tenant.Commit(Token);
        return result;
    }

    private static async Task<string?> Title(HttpResponseMessage response) =>
        (await response.Content.ReadFromJsonAsync<JsonElement>(Token)).GetProperty("title").GetString();

    private static async Task<T> PutFor<T>(ApiClient client, string path, object body)
    {
        var response = await client.Put(path, body);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    private static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
