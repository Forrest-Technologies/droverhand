namespace Drover.Data.Mappings;

public sealed class RoutineDeliveryMapping : IEntityTypeConfiguration<RoutineDelivery>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<RoutineDelivery> builder)
    {
        builder.ToTable("routine_deliveries");
        builder.HasKey(delivery => delivery.Id);
        builder.Property(delivery => delivery.Id).ValueGeneratedNever();
        builder.Property(delivery => delivery.SignedBodyHash).HasMaxLength(64);
        builder.Property(delivery => delivery.ReceivedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(delivery => delivery.Outcome);
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.DeliveryId }).IsUnique();
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.SignedBodyHash })
            .IsUnique()
            .HasFilter("signed_body_hash IS NOT NULL");
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.ReceivedAt });
        builder.WithinSpace<RoutineDelivery, BotSchedule>(nameof(RoutineDelivery.ScheduleId), onDelete: DeleteBehavior.Cascade);
    }

    #endregion
}
