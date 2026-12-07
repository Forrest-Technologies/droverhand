namespace Drover.Server.Tests.Support;

/// <summary>
/// A server with the scripted model provider and the helpers the model picker's tests share: connections and
/// catalog entries to seed, people to sign in, and the space's own address.
/// </summary>
public abstract class ModelPickerTestBase(PostgresServer postgres) : ServerTestBase(postgres)
{
    #region Overrides

    protected override void ConfigureServices(IServiceCollection services)
    {
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel()));
        services.AddSingleton<IModelClientProvider>(_ => new ScriptedModelProvider(new ScriptedModel(), FakeModelSignIn.OpenKind));
        services.AddSingleton<IModelSignIn>(new FakeModelSignIn(FakeModelSignIn.OpenKind, isPersonalPlan: false));
    }

    #endregion

    #region Protected Methods

    protected static string Space(Guid spaceId) => $"/api/spaces/{spaceId}";

    protected async Task<ApiClient> SignIn(string email, string password)
    {
        var client = NewClient();
        (await client.SignIn(email, password)).EnsureSuccessStatusCode();
        return client;
    }

    protected static async Task<ModelConnectionSummary> CreateConnection(
        ApiClient client,
        Guid spaceId,
        string name,
        string? defaultModel = null)
    {
        var response = await client.Post(
            $"{Space(spaceId)}/model-connections",
            new CreateModelConnectionRequest(ScriptedModelProvider.ConnectionKind, name, null, null, defaultModel));
        response.StatusCode.Should().Be(HttpStatusCode.Created, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<ModelConnectionSummary>(Token))!;
    }

    protected Task SeedModel(
        (Guid UserId, Guid SpaceId) person,
        Guid connectionId,
        string modelId,
        string name,
        ModelPricing? pricing = null,
        string[]? traits = null,
        ModelCapabilities? capabilities = null) =>
        InSpace(person, services =>
        {
            services.GetRequiredService<DroverDbContext>().ModelCatalog.Add(new ModelCatalogEntry
            {
                ModelConnectionId = connectionId,
                Model = modelId,
                DisplayName = name,
                Pricing = pricing ?? new(),
                Capabilities = capabilities ?? new(),
                Traits = traits ?? [],
                State = AvailabilityState.Available,
                LastSeenAt = Time.GetUtcNow(),
            });
            return Task.CompletedTask;
        });

    protected async Task InSpace((Guid UserId, Guid SpaceId) person, Func<IServiceProvider, Task> work)
    {
        await using var scope = Services.CreateAsyncScope();
        scope.ServiceProvider.GetRequiredService<TenantContext>().Set(person.SpaceId, person.UserId);
        await using var tenant = await scope.ServiceProvider.GetRequiredService<TenantScope>().Begin(Token);
        await work(scope.ServiceProvider);
        await tenant.Commit(Token);
    }

    protected static async Task<T> GetFor<T>(ApiClient client, string path)
    {
        var response = await client.Get(path);
        response.StatusCode.Should().Be(HttpStatusCode.OK, await response.Content.ReadAsStringAsync(Token));
        return (await response.Content.ReadFromJsonAsync<T>(Token))!;
    }

    #endregion
}
