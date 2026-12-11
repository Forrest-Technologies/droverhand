namespace Drover.Data.Mappings;

public sealed class ConnectorBotMapping : IEntityTypeConfiguration<ConnectorBot>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<ConnectorBot> builder)
    {
        builder.ToTable(
            "connector_bots",
            table => table.HasCheckConstraint("ck_connector_bots_one_person", "audience_user_id <> sys.everyone()"));

        // The person is in the key, as in the key to the computer, so a row can never name another person's computer.
        builder.HasKey(chosen => new { chosen.SpaceId, chosen.ConnectorId, chosen.AudienceUserId, chosen.BotId });

        builder.HasIndex(chosen => new { chosen.SpaceId, chosen.BotId })
            .HasDatabaseName("ix_connector_bots_space_id_bot_id");

        // Removing the computer or the bot removes the choice with it, in the same transaction.
        builder.WithinSpace<ConnectorBot, Connector>(
            nameof(ConnectorBot.ConnectorId),
            audience: true,
            onDelete: DeleteBehavior.Cascade,
            constraintName: "fk_connector_bots_connectors");
        builder.WithinSpace<ConnectorBot, Bot>(
            nameof(ConnectorBot.BotId),
            onDelete: DeleteBehavior.Cascade,
            constraintName: "fk_connector_bots_bots_space_id_bot_id");
    }

    #endregion
}
