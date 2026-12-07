namespace Drover.Data.Mappings;

public sealed class PhoneCallMapping : IEntityTypeConfiguration<PhoneCall>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<PhoneCall> builder)
    {
        builder.ToTable("phone_calls");
        builder.HasKey(call => call.Id);
        builder.Property(call => call.Id).ValueGeneratedNever();
        builder.Property(call => call.ProviderKind).HasMaxLength(64);
        builder.Property(call => call.ProviderCallId).HasMaxLength(200);
        builder.Property(call => call.PhoneNumber).HasMaxLength(32);
        builder.Property(call => call.TaskSummary).HasMaxLength(2000);
        builder.Property(call => call.CreatedAt).HasDefaultValueSql("now()");
        builder.Property(call => call.UpdatedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(call => call.Status);
        builder.HasIndex(call => new { call.SpaceId, call.RunId });
        builder.WithinSpace<PhoneCall, Bot>(nameof(PhoneCall.BotId));
        builder.WithinSpace<PhoneCall, ChatThread>(nameof(PhoneCall.ThreadId), audience: true);
        builder.WithinSpace<PhoneCall, Run>(nameof(PhoneCall.RunId));
        builder.ReferencesUser(nameof(PhoneCall.PrincipalUserId));
    }

    #endregion
}
