namespace Drover.Data.Mappings;

public sealed class ConnectorThreadApprovalMapping : IEntityTypeConfiguration<ConnectorThreadApproval>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<ConnectorThreadApproval> builder)
    {
        builder.ToTable(
            "connector_thread_approvals",
            table => table.HasCheckConstraint(
                "ck_connector_thread_approvals_one_person",
                "audience_user_id <> sys.everyone()"));

        builder.HasKey(approval => new { approval.SpaceId, approval.ConnectorId, approval.ThreadId, approval.BotId, approval.Scope });
        builder.HasEnumColumn(approval => approval.Scope).HasDefaultValue(ConnectorApprovalScope.Folder);
        builder.Property(approval => approval.ApprovedAt).HasDefaultValueSql("now()");
        builder.Property(approval => approval.ApprovedShared).HasDefaultValue(false);

        builder.HasIndex(approval => new { approval.SpaceId, approval.ConnectorId, approval.BotId })
            .HasDatabaseName("ix_connector_thread_approvals_space_id_connector_id_bot_id");

        // thread_id and bot_id are plain columns: threads may carry the everyone audience while connectors never can.
        builder.WithinSpace<ConnectorThreadApproval, Connector>(
            nameof(ConnectorThreadApproval.ConnectorId),
            audience: true,
            onDelete: DeleteBehavior.Cascade,
            constraintName: "fk_connector_thread_approvals_connectors");
        builder.ReferencesUser(nameof(ConnectorThreadApproval.ApprovedBy), "fk_connector_thread_approvals_users_approved_by");
    }

    #endregion
}
