namespace Drover.Data.Mappings;

public sealed class BotScheduleMapping : IEntityTypeConfiguration<BotSchedule>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<BotSchedule> builder)
    {
        builder.ToTable("bot_schedules");
        builder.HasKey(schedule => schedule.Id);
        builder.Property(schedule => schedule.Id).ValueGeneratedNever();
        builder.HasEnumColumn(schedule => schedule.Trigger).HasDefaultValue(ScheduleTrigger.Time);
        builder.Property(schedule => schedule.Cron).HasMaxLength(100);
        builder.Property(schedule => schedule.CallKey).HasMaxLength(64);
        builder.Property(schedule => schedule.CallsToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsRefusedToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsThisHour).HasDefaultValue(0);
        builder.HasIndex(schedule => schedule.CallKey).IsUnique().HasFilter("call_key IS NOT NULL");

        // A call routine has an address and a secret and no time; a time routine has a time and neither of the others.
        builder.ToTable(table => table.HasCheckConstraint(
            "ck_bot_schedules_call",
            "(trigger = 'call' AND call_key IS NOT NULL AND call_secret_hash IS NOT NULL AND cron = '' AND next_run_at IS NULL) "
            + "OR (trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL)"));
        builder.Property(schedule => schedule.TimeZone).HasMaxLength(100);
        builder.HasEnumColumn(schedule => schedule.ThreadMode);
        builder.HasEnumColumn(schedule => schedule.LastOutcome);
        builder.Property(schedule => schedule.FailedAttempts).HasDefaultValue(0);
        builder.HasIndex(schedule => schedule.NextRunAt).HasFilter("enabled AND next_run_at IS NOT NULL");
        builder.WithinSpace<BotSchedule, Bot>(nameof(BotSchedule.BotId));
        builder.ReferencesUser(nameof(BotSchedule.OwnerUserId));
    }

    #endregion
}
