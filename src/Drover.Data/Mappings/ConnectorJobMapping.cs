namespace Drover.Data.Mappings;

public sealed class ConnectorJobMapping : IEntityTypeConfiguration<ConnectorJob>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<ConnectorJob> builder)
    {
        builder.ToTable(
            "connector_jobs",
            table => table.HasCheckConstraint("ck_connector_jobs_one_person", "audience_user_id <> sys.everyone()"));

        builder.HasKey(job => job.Id);
        builder.Property(job => job.Id).ValueGeneratedNever();
        builder.HasEnumColumn(job => job.Kind);
        builder.Property(job => job.Request).HasColumnType("jsonb").HasDefaultValueSql("'{}'::jsonb");
        builder.HasEnumColumn(job => job.Status);
        builder.Property(job => job.Unattended).HasDefaultValue(false);
        builder.Property(job => job.Shared).HasDefaultValue(false);
        builder.Property(job => job.Result).HasColumnType("jsonb");
        builder.Property(job => job.CreatedAt).HasDefaultValueSql("now()");

        builder.HasIndex(job => new { job.SpaceId, job.ConnectorId, job.Status, job.Id })
            .HasDatabaseName("ix_connector_jobs_space_id_connector_id_status_id");
        builder.HasIndex(job => new { job.SpaceId, job.ToolCallId })
            .HasDatabaseName("ix_connector_jobs_space_id_tool_call_id");

        // tool_call_id is a plain column: tool_calls carries a thread's audience, which may be everyone.
        builder.WithinSpace<ConnectorJob, Connector>(
            nameof(ConnectorJob.ConnectorId),
            audience: true,
            onDelete: DeleteBehavior.Cascade,
            constraintName: "fk_connector_jobs_connectors");
    }

    #endregion
}
