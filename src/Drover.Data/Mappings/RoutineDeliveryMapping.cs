namespace Drover.Data.Mappings;

public sealed class RoutineDeliveryMapping : IEntityTypeConfiguration<RoutineDelivery>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<RoutineDelivery> builder)
    {
        builder.ToTable("routine_deliveries");
        builder.HasKey(delivery => delivery.Id);
        builder.Property(delivery => delivery.Id).ValueGeneratedNever();
        builder.Property(delivery => delivery.EventKind).HasMaxLength(RoutineDelivery.MaxEventKindLength);
        builder.Property(delivery => delivery.SignedBodyHash).HasMaxLength(64);
        builder.Property(delivery => delivery.ReceivedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(delivery => delivery.Outcome);
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.DeliveryId })
            .IsUnique()
            .HasFilter($"delivery_id IS NOT NULL AND {RoutineDelivery.KeyOutcomes}");
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.SignedBodyHash })
            .IsUnique()
            .HasFilter($"signed_body_hash IS NOT NULL AND {RoutineDelivery.KeyOutcomes}");
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.ReceivedAt, delivery.Id });
        builder.HasIndex(delivery => new { delivery.SpaceId, delivery.ScheduleId, delivery.ReceivedAt, delivery.Id })
            .HasDatabaseName("ix_routine_deliveries_log")
            .HasFilter(RoutineDelivery.LogOutcomes);
        builder.WithinSpace<RoutineDelivery, BotSchedule>(nameof(RoutineDelivery.ScheduleId), onDelete: DeleteBehavior.Cascade);
    }

    #endregion
}
