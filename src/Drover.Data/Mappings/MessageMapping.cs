namespace Drover.Data.Mappings;

public sealed class MessageMapping : IEntityTypeConfiguration<Message>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<Message> builder)
    {
        builder.ToTable("messages");
        builder.HasKey(message => message.Id);
        builder.Property(message => message.Id).ValueGeneratedNever();
        builder.Property(message => message.Parts).HasJsonRecord("'[]'::jsonb");
        builder.Property(message => message.Withheld).HasDefaultValue(false);
        builder.Property(message => message.Tainted).HasDefaultValue(false);
        builder.HasEnumColumn(message => message.Mark);
        builder.Property(message => message.Model).HasMaxLength(200);
        builder.Property(message => message.CreatedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(message => message.Role);
        builder.HasIndex(message => new { message.SpaceId, message.ThreadId, message.Position })
            .IsUnique()
            .HasFilter("shelved_at IS NULL");
        builder.HasIndex(message => new { message.SpaceId, message.CreatedAt, message.Id })
            .IsDescending(false, true, true)
            .HasFilter("position IS NOT NULL AND shelved_at IS NULL AND role IN ('user', 'assistant')");
        builder.ToTable(table => table.HasCheckConstraint("ck_messages_deleted", "deleted_at IS NULL OR shelved_at IS NOT NULL"));
        builder.WithinSpace<Message, ChatThread>(nameof(Message.ThreadId), audience: true);
        builder.WithinSpace<Message, Run>(nameof(Message.RunId));
        builder.WithinSpace<Message, Bot>(nameof(Message.AuthorBotId));
        builder.WithinSpace<Message, Message>(nameof(Message.ParentId), audience: true);
        builder.ReferencesUser(nameof(Message.AuthorUserId));
    }

    #endregion
}
