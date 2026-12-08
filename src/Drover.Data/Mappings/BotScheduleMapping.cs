namespace Drover.Data.Mappings;

public sealed class BotScheduleMapping : IEntityTypeConfiguration<BotSchedule>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<BotSchedule> builder)
    {
        builder.Property(schedule => schedule.AcceptingCalls).HasDefaultValue(true);
        builder.ToTable("bot_schedules");
        builder.HasKey(schedule => schedule.Id);
        builder.Property(schedule => schedule.Id).ValueGeneratedNever();
        builder.HasEnumColumn(schedule => schedule.Trigger).HasDefaultValue(ScheduleTrigger.Time);
        builder.Property(schedule => schedule.Cron).HasMaxLength(100);
        builder.Property(schedule => schedule.CallKey).HasMaxLength(64);
        builder.Property(schedule => schedule.EmailSenders).HasColumnType("text[]").HasDefaultValueSql("'{}'::text[]");
        builder.HasEnumColumn(schedule => schedule.EmailSenderRule).HasDefaultValue(EmailSenderRule.ListedSenders);
        builder.Property(schedule => schedule.CallsToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsRefusedToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsStartedToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsFilteredToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsRepeatedToday).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallsThisHour).HasDefaultValue(0);
        builder.Property(schedule => schedule.CallAuthJson).HasColumnName("call_auth").HasColumnType("jsonb");
        builder.Property(schedule => schedule.EventFilterJson).HasColumnName("event_filter").HasColumnType("jsonb");
        builder.Property(schedule => schedule.LastCallRefusalJson).HasColumnName("last_refusal").HasColumnType("jsonb");
        builder.HasIndex(schedule => schedule.CallKey).IsUnique().HasFilter("call_key IS NOT NULL");
        builder.HasIndex(schedule => schedule.EmailKeyHash).IsUnique().HasFilter("email_key_hash IS NOT NULL");

        // A call routine has an address and a secret and no time; an email routine has an address hash and no time; a
        // time routine has a time and neither of the others.
        builder.ToTable(table => table.HasCheckConstraint(
            "ck_bot_schedules_call",
            "(trigger = 'call' AND call_key IS NOT NULL AND cron = '' AND next_run_at IS NULL AND email_key_hash IS NULL AND "
            + "((call_secret_hash IS NOT NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL) OR "
            + "(call_secret_hash IS NULL AND call_signing_secret_id IS NOT NULL AND call_auth IS NOT NULL))) OR "
            + "(trigger = 'email' AND email_key_hash IS NOT NULL AND cron = '' AND next_run_at IS NULL AND call_key IS NULL "
            + "AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL AND call_auth IS NULL AND event_filter IS NULL) OR "
            + "(trigger = 'time' AND call_key IS NULL AND call_secret_hash IS NULL AND call_signing_secret_id IS NULL "
            + "AND call_auth IS NULL AND event_filter IS NULL AND email_key_hash IS NULL)"));
        builder.Property(schedule => schedule.TimeZone).HasMaxLength(100);
        builder.HasEnumColumn(schedule => schedule.ThreadMode);
        builder.HasEnumColumn(schedule => schedule.LastOutcome);
        builder.Property(schedule => schedule.FailedAttempts).HasDefaultValue(0);
        builder.HasIndex(schedule => schedule.NextRunAt).HasFilter("enabled AND next_run_at IS NOT NULL");
        builder.WithinSpace<BotSchedule, Bot>(nameof(BotSchedule.BotId));
        // Signing secrets have a space audience, even though the routine itself has no audience.
        builder.Property<Guid>(nameof(IAudienceScoped.AudienceUserId)).HasDefaultValue(Audience.Everyone);
        builder.ToTable(table => table.HasCheckConstraint(
            "ck_bot_schedules_call_signing_audience", "audience_user_id = '00000000-0000-0000-0000-000000000000'::uuid"));
        builder.HasIndex(nameof(BotSchedule.SpaceId), nameof(BotSchedule.CallSigningSecretId), nameof(IAudienceScoped.AudienceUserId))
            .HasDatabaseName("ix_bot_schedules_call_signing_secret");
        builder.WithinSpace<BotSchedule, Secret>(nameof(BotSchedule.CallSigningSecretId), audience: true,
            constraintName: "fk_bot_schedules_secrets_call_signing_secret");
        builder.ReferencesUser(nameof(BotSchedule.OwnerUserId));
    }

    #endregion
}
