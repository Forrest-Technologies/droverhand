namespace Drover.Data.Mappings;

public sealed class SpaceInstructionMapping : IEntityTypeConfiguration<SpaceInstruction>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<SpaceInstruction> builder)
    {
        builder.ToTable("space_instructions");
        builder.HasKey(block => block.Id);
        builder.Property(block => block.Id).ValueGeneratedNever();
        builder.Property(block => block.Name).HasMaxLength(SpaceInstruction.MaxNameLength);
        builder.Property(block => block.Text).HasMaxLength(SpaceInstruction.MaxTextLength);
        builder.Property(block => block.Enabled).HasDefaultValue(true).HasSentinel(true);
        builder.Property(block => block.CreatedAt).HasDefaultValueSql("now()");
        builder.Property(block => block.UpdatedAt).HasDefaultValueSql("now()");
        builder.HasIndex(block => new { block.SpaceId, block.Position });
        builder.ToTable(table =>
        {
            table.HasCheckConstraint("ck_space_instructions_name", "char_length(btrim(name)) > 0");
            table.HasCheckConstraint("ck_space_instructions_position", "position >= 0");
        });
    }

    #endregion
}
