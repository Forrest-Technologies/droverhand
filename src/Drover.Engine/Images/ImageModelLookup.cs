namespace Drover.Engine.Images;

/// <summary>The available image models shared by generated looks and the image tool. Called inside a tenant scope.</summary>
public sealed class ImageModelLookup(
    TenantScope scope,
    BotRepository bots,
    ModelConnectionRepository connections,
    ModelConnectionService discovery,
    IEnumerable<IModelImageGenerator> generators,
    ModelProviderCatalog providers)
{
    #region Public Methods

    /// <summary>Refreshes older catalogs that have never discovered images, with no tenant scope held on the wire.</summary>
    public async Task RefreshMissingModels(Guid botId, CancellationToken cancellationToken)
    {
        List<Guid> missing = [];
        await using (var work = await scope.Begin(cancellationToken))
        {
            if (await bots.FindBot(botId, cancellationToken) is null)
            {
                return;
            }

            foreach (var connection in await connections.ListConnections(cancellationToken))
            {
                if (providers.IsOffered(connection.Kind) && generators.Any(generator => generator.Kind == connection.Kind)
                    && !(await connections.ListCatalog(connection.Id, cancellationToken))
                        .Any(entry => entry.Capabilities.ImageGeneration || entry.EffectiveCapabilities.ImageGeneration))
                {
                    missing.Add(connection.Id);
                }
            }

            await work.Commit(cancellationToken);
        }

        foreach (var connectionId in missing)
        {
            await discovery.RefreshModels(connectionId, cancellationToken);
        }
    }

    public async Task<IReadOnlyList<ImageModelChoice>> List(Guid preferredConnectionId, CancellationToken cancellationToken)
    {
        List<ImageModelChoice> choices = [];
        foreach (var connection in await connections.ListConnections(cancellationToken))
        {
            if (!providers.IsOffered(connection.Kind)
                || generators.FirstOrDefault(generator => generator.Kind == connection.Kind) is not { } generator)
            {
                continue;
            }

            choices.AddRange((await connections.ListCatalog(connection.Id, cancellationToken))
                .Where(entry => entry.State == AvailabilityState.Available && entry.EffectiveCapabilities.ImageGeneration)
                .Select(entry => new ImageModelChoice(connection, entry, generator)));
        }

        return [.. choices
            .OrderBy(choice => choice.Connection.Id == preferredConnectionId ? 0 : 1)
            .ThenBy(choice => KnownPrice(choice.Entry.EffectivePricing) is null ? 1 : 0)
            .ThenBy(choice => KnownPrice(choice.Entry.EffectivePricing))];
    }

    public IReadOnlyList<BotLookProvider> ListProviders() =>
        [.. providers.Offered
            .Where(provider => generators.Any(generator => generator.Kind == provider.Kind))
            .SelectMany(provider => (BotLookProvider[])
            [
                new(provider.Kind, provider.DisplayName),
                .. (provider.NamedProviders ?? []).Where(named => named.Id == "xai")
                    .Select(named => new BotLookProvider(named.Id, named.DisplayName)),
            ])];

    #endregion

    #region Private Methods

    // Prices in other currencies cannot be compared without an exchange rate.
    private static decimal? KnownPrice(ModelPricing price) =>
        price.Currency == "USD" ? price.ImagePerGeneration ?? price.OutputPerMillion ?? price.InputPerMillion : null;

    #endregion
}


/// <summary>A catalog choice and the adapter that can generate it.</summary>
public sealed record ImageModelChoice(
    ModelConnection Connection,
    ModelCatalogEntry Entry,
    IModelImageGenerator Generator);
