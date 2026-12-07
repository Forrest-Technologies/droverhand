
namespace Drover.Data.Mappings;

public sealed class RuleSuggestionMapping : IEntityTypeConfiguration<RuleSuggestion>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<RuleSuggestion> builder)
    {
        builder.ToTable(
            "rule_suggestions",
            table =>
            {
                table.HasCheckConstraint("ck_rule_suggestions_statement", "char_length(statement) BETWEEN 1 AND 200");
                table.HasCheckConstraint("ck_rule_suggestions_statement_key", "statement_key ~ '^[0-9a-f]{64}$'");
                table.HasCheckConstraint("ck_rule_suggestions_checkpoint_allowed", "checkpoint IN ('before_tool', 'before_reply')");
                table.HasCheckConstraint("ck_rule_suggestions_effect_allowed", "effect IN ('ask', 'block', 'stop')");
                table.HasCheckConstraint(
                    "ck_rule_suggestions_closed_reason",
                    "closed_reason IS NULL OR closed_reason IN ('bot_removed', 'no_longer_editor', 'judged_rules_off')");
            });
        builder.HasKey(suggestion => suggestion.Id);
        builder.Property(suggestion => suggestion.Id).ValueGeneratedNever();
        builder.Property(suggestion => suggestion.Statement).HasMaxLength(200);
        builder.Property(suggestion => suggestion.StatementKey).HasMaxLength(64);
        builder.Property(suggestion => suggestion.ClosedReason).HasMaxLength(40);
        builder.Property(suggestion => suggestion.CreatedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(suggestion => suggestion.Checkpoint);
        builder.HasEnumColumn(suggestion => suggestion.Effect);
        builder.HasEnumColumn(suggestion => suggestion.Status);
        builder.HasEnumColumn(suggestion => suggestion.ToolScope);

        // One waiting suggestion per conversation, whoever is waiting on it: the unique index is what keeps two
        // messages sent in quick succession from both being offered, whoever the check sees first.
        builder.HasIndex(suggestion => new { suggestion.SpaceId, suggestion.ThreadId })
            .IsUnique()
            .HasFilter("status = 'waiting'")
            .HasDatabaseName("ux_rule_suggestions_waiting_thread");
        builder.HasIndex(suggestion => new { suggestion.SpaceId, suggestion.BotId, suggestion.StatementKey })
            .HasDatabaseName("ix_rule_suggestions_space_id_bot_id_statement_key");
        builder.HasIndex(suggestion => new { suggestion.SpaceId, suggestion.MessageId })
            .HasDatabaseName("ix_rule_suggestions_space_id_message_id");

        // The suggestion belongs to the message and to the thread: removing either takes the suggestion with it.
        // It reaches anyone the thread reaches, so an audience that cannot see the thread cannot see the suggestion.
        builder.WithinSpace<RuleSuggestion, ChatThread>(nameof(RuleSuggestion.ThreadId), true, DeleteBehavior.Cascade, "fk_rule_suggestions_threads_thread_id_audience_user_id");
        builder.WithinSpace<RuleSuggestion, Message>(nameof(RuleSuggestion.MessageId), true, DeleteBehavior.Cascade, "fk_rule_suggestions_messages_message_id_audience_user_id");
        builder.WithinSpace<RuleSuggestion, Bot>(nameof(RuleSuggestion.BotId), constraintName: "fk_rule_suggestions_bots_space_id_bot_id");
        builder.ReferencesUser(nameof(RuleSuggestion.UserId), "fk_rule_suggestions_asp_net_users_user_id");
    }

    #endregion
}
