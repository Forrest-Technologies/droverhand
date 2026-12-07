namespace Drover.Data.Mappings;

public sealed class BotRuleMapping : IEntityTypeConfiguration<BotRule>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<BotRule> builder)
    {
        builder.ToTable("bot_rules", table =>
        {
            table.HasCheckConstraint("ck_bot_rules_position", "position >= 0");

            // Only a space rule is locked or switched off for some bots; a bot's own rule binds everything beneath it.
            table.HasCheckConstraint("ck_bot_rules_space_only", "bot_id IS NULL OR (NOT locked AND cardinality(off_for_bot_ids) = 0)");
            table.HasCheckConstraint("ck_bot_rules_locked_for_all", "NOT locked OR cardinality(off_for_bot_ids) = 0");
        });
        builder.HasKey(rule => rule.Id);
        builder.Property(rule => rule.Id).ValueGeneratedNever();
        builder.Property(rule => rule.Name).HasMaxLength(100);
        builder.Property(rule => rule.Conditions).HasJsonRecord("'[]'::jsonb");
        builder.HasEnumColumn(rule => rule.Checkpoint);
        builder.HasEnumColumn(rule => rule.Effect);
        builder.Property(rule => rule.OffForBotIds).HasDefaultValueSql("'{}'::uuid[]");
        builder.WithinSpace<BotRule, Bot>(nameof(BotRule.BotId));
        builder.WithinSpace<BotRule, Bot>(nameof(BotRule.ManagingBotId));
        builder.ReferencesUser(nameof(BotRule.CreatedByUserId));
    }

    #endregion
}
