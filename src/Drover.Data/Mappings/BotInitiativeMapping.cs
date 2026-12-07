namespace Drover.Data.Mappings;

public sealed class BotInitiativeMapping : IEntityTypeConfiguration<BotInitiative>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<BotInitiative> builder)
    {
        builder.ToTable("bot_initiative");
        builder.HasKey(setting => new { setting.SpaceId, setting.BotId, setting.AudienceUserId });
        builder.HasEnumColumn(setting => setting.Level)
            .HasDefaultValue(InitiativeLevel.Draft)
            .HasSentinel((InitiativeLevel)(-1));
        builder.Property(setting => setting.Sources).HasJsonRecord("'[\"conversations\",\"notes\",\"tool_reads\"]'::jsonb");
        builder.Property(setting => setting.QuietHours).HasJsonRecord(
            "'{\"start\":\"21:00:00\",\"end\":\"07:00:00\",\"time_zone\":\"UTC\"}'::jsonb");
        builder.Property(setting => setting.BriefTime).HasDefaultValue(new TimeOnly(8, 0));
        builder.Property(setting => setting.DailyBudget).HasJsonRecord();
        builder.Property(setting => setting.ChangeFeeds).HasJsonRecord("'[]'::jsonb");
        builder.Property(setting => setting.Fingerprint).HasMaxLength(64);
        builder.HasEnumColumn(setting => setting.ActAfterUntrusted).HasDefaultValue(UntrustedAction.Ask);
        builder.Property(setting => setting.MutedTopics).HasJsonRecord("'[]'::jsonb");
        builder.Property(setting => setting.Kinds).HasJsonRecord(
            "'{\"morning_brief\":true,\"heads_up\":true,\"ready_draft\":true}'::jsonb");
        builder.HasEnumColumn(setting => setting.DreamApply).HasDefaultValue(DreamApply.Review);
        builder.Property(setting => setting.UpdatedAt).HasDefaultValueSql("now()");
        builder.WithinSpace<BotInitiative, Bot>(nameof(BotInitiative.BotId));
    }

    #endregion
}
