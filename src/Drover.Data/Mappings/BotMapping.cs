namespace Drover.Data.Mappings;

public sealed class BotMapping : IEntityTypeConfiguration<Bot>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<Bot> builder)
    {
        builder.ToTable("bots");
        builder.HasKey(bot => bot.Id);
        builder.Property(bot => bot.Id).ValueGeneratedNever();
        builder.Property(bot => bot.Name).HasMaxLength(200);
        builder.Property(bot => bot.Handle).HasMaxLength(100);
        builder.Property(bot => bot.HandleChosen).HasDefaultValue(false);
        builder.Property(bot => bot.AcceptsBotRequests).HasDefaultValue(true);
        builder.Property(bot => bot.SuggestRules).HasDefaultValue(true);
        builder.Property(bot => bot.InitiativeAllowed).HasDefaultValue(true).HasSentinel(true);
        builder.Property(bot => bot.IgnoresSpaceInstructions).HasDefaultValue(false);
        builder.Property(bot => bot.Model).HasMaxLength(200);
        builder.Property(bot => bot.Avatar).HasJsonRecord();
        builder.Property(bot => bot.ModelSettings).HasJsonRecord();
        builder.Property(bot => bot.MemorySettings).HasJsonRecord();
        builder.Property(bot => bot.SandboxSettings).HasJsonRecord();
        builder.Property(bot => bot.Voice).HasJsonRecord(defaultSql: null);
        builder.Property(bot => bot.BuildLimits).HasJsonRecord();
        builder.Property(bot => bot.RunLimits).HasJsonRecord();
        builder.HasEnumColumn(bot => bot.SandboxPolicy);
        builder.HasEnumColumn(bot => bot.Status);
        builder.HasEnumColumn(bot => bot.ApprovalLevel);
        builder.ToTable(table => table.HasCheckConstraint("ck_bots_depth", "depth >= 0"));
        builder.WithinSpace<Bot, Bot>(nameof(Bot.ParentBotId));
        builder.WithinSpace<Bot, Bot>(nameof(Bot.CreatedByBotId));
        builder.WithinSpace<Bot, ModelConnection>(nameof(Bot.ModelConnectionId));
        builder.ReferencesUser(nameof(Bot.CreatedByUserId));
    }

    #endregion
}
