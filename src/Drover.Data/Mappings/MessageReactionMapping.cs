namespace Drover.Data.Mappings;

public sealed class MessageReactionMapping : IEntityTypeConfiguration<MessageReaction>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<MessageReaction> builder)
    {
        builder.ToTable("message_reactions");
        builder.HasKey(reaction => reaction.Id);
        builder.Property(reaction => reaction.Id).ValueGeneratedNever();
        builder.Property(reaction => reaction.Key).HasMaxLength(32);
        builder.Property(reaction => reaction.Note).HasMaxLength(500);
        builder.Property(reaction => reaction.Reason).HasMaxLength(500);
        builder.Property(reaction => reaction.CreatedAt).HasDefaultValueSql("now()");
        builder.ToTable(table => table.HasCheckConstraint(
            "ck_message_reactions_reactor",
            "(reactor_user_id IS NULL) <> (reactor_bot_id IS NULL)"));
        builder.HasIndex(reaction => new { reaction.SpaceId, reaction.MessageId, reaction.ReactorUserId, reaction.Key })
            .IsUnique()
            .HasFilter("reactor_user_id IS NOT NULL");
        builder.HasIndex(reaction => new { reaction.SpaceId, reaction.MessageId, reaction.ReactorBotId, reaction.Key })
            .IsUnique()
            .HasFilter("reactor_bot_id IS NOT NULL");
        builder.HasIndex(reaction => new { reaction.SpaceId, reaction.MessageId });

        // A reaction reaches exactly the people its message reaches, and sharing or narrowing the thread carries the
        // new audience along the link. The thread id is a plain column: a second cascading key would cascade twice.
        builder.WithinSpace<MessageReaction, Message>(
            nameof(MessageReaction.MessageId),
            audience: true,
            onDelete: DeleteBehavior.Cascade,
            constraintName: "fk_message_reactions_messages_message_id_audience_user_id");
        builder.ReferencesUser(nameof(MessageReaction.ReactorUserId), "fk_message_reactions_asp_net_users_reactor_user_id");
    }

    #endregion
}
