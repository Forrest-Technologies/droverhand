namespace Drover.Data.Mappings;

public sealed class LookJobMapping : IEntityTypeConfiguration<LookJob>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<LookJob> builder)
    {
        builder.ToTable("look_jobs");
        builder.HasKey(job => job.Id);
        builder.Property(job => job.Id).ValueGeneratedNever();
        builder.Property(job => job.Status).HasMaxLength(16);
        builder.Property(job => job.Step).HasMaxLength(16);
        builder.Property(job => job.Description).HasMaxLength(1500);
        builder.Property(job => job.Model).HasMaxLength(200);
        builder.Property(job => job.Problem).HasMaxLength(500);
        builder.Property(job => job.Note).HasMaxLength(500);
        builder.Property(job => job.Sheet).HasJsonRecord(defaultSql: null);
        builder.Property(job => job.CreatedAt).HasDefaultValueSql("now()");
        builder.Property(job => job.UpdatedAt).HasDefaultValueSql("now()");

        // One job for each bot: starting again replaces the job, so a bot never has two looks being made at once.
        builder.HasIndex(job => new { job.SpaceId, job.BotId }).IsUnique();
        builder.WithinSpace<LookJob, Bot>(nameof(LookJob.BotId), onDelete: DeleteBehavior.Cascade);
    }

    #endregion
}
