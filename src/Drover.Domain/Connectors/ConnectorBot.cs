namespace Drover.Domain.Connectors;

/// <summary>
/// One bot its person chose to use one of their computers. Read only while the computer's
/// <see cref="Connector.OnlyChosenBots"/> is on: then a bot with no row here never reaches that computer. Keyed by
/// <c>(space_id, connector_id, audience_user_id, bot_id)</c>, and gone with its computer or its bot.
/// </summary>
public sealed class ConnectorBot : ISpaceOwned, IAudienceScoped
{
    #region Properties

    public Guid SpaceId { get; set; }

    public Guid AudienceUserId { get; set; }

    public Guid ConnectorId { get; set; }

    public Guid BotId { get; set; }

    #endregion
}
