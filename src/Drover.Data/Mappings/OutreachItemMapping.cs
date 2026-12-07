namespace Drover.Data.Mappings;

public sealed class OutreachItemMapping : IEntityTypeConfiguration<OutreachItem>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<OutreachItem> builder)
    {
        builder.ToTable("initiative_outreach");
        builder.HasKey(item => item.Id);
        builder.Property(item => item.Id).ValueGeneratedNever();
        builder.HasEnumColumn(item => item.Kind);
        builder.HasEnumColumn(item => item.State).HasDefaultValue(OutreachState.Held).HasSentinel((OutreachState)(-1));
        builder.HasEnumColumn(item => item.Feedback);
        builder.Property(item => item.Text).HasMaxLength(4000);
        builder.Property(item => item.Ref).HasMaxLength(400);
        builder.Property(item => item.Fingerprint).HasMaxLength(64);
        builder.Property(item => item.Tainted).HasDefaultValue(false);
        builder.Property(item => item.CreatedAt).HasDefaultValueSql("now()");
        builder.HasIndex(item => new { item.SpaceId, item.BotId, item.AudienceUserId, item.Fingerprint });
        builder.HasIndex(item => new { item.SpaceId, item.BotId, item.AudienceUserId, item.CreatedAt });
        builder.HasIndex(item => item.MessageId).HasFilter("message_id IS NOT NULL");
        builder.WithinSpace<OutreachItem, Bot>(nameof(OutreachItem.BotId));

        // The message and the draft conversation are plain columns, not keys. A row outlives the message it made: a person
        // who deletes it still keeps what they put down or asked less of, and a key that restricted deletes would block that.
    }

    #endregion
}
