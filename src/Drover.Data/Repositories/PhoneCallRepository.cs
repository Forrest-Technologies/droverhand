namespace Drover.Data.Repositories;

/// <summary>Stores outbound phone calls inside the short tenant transaction that recorded them.</summary>
public sealed class PhoneCallRepository(DroverDbContext db)
{
    #region Public Methods

    public void Add(PhoneCall call) => db.PhoneCalls.Add(call);

    public Task<PhoneCall?> FindByProviderCallId(string providerCallId, CancellationToken cancellationToken) =>
        db.PhoneCalls.AsNoTracking()
            .SingleOrDefaultAsync(call => call.ProviderCallId == providerCallId, cancellationToken);

    public Task<PhoneCall?> Get(Guid id, CancellationToken cancellationToken) =>
        db.PhoneCalls.SingleOrDefaultAsync(call => call.Id == id, cancellationToken);

    #endregion
}
