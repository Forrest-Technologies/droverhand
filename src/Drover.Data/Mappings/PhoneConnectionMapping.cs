namespace Drover.Data.Mappings;

public sealed class PhoneConnectionMapping : IEntityTypeConfiguration<PhoneConnection>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<PhoneConnection> builder)
    {
        builder.ToTable("phone_connections");
        builder.HasKey(connection => connection.Id);
        builder.Property(connection => connection.Id).ValueGeneratedNever();
        builder.HasIndex(connection => new { connection.SpaceId, connection.Kind }).IsUnique();
        builder.Property(connection => connection.Kind).HasMaxLength(64);
        builder.Property(connection => connection.LastError).HasMaxLength(1000);
        builder.Property(connection => connection.CreatedAt).HasDefaultValueSql("now()");
        builder.Property(connection => connection.UpdatedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(connection => connection.Status);
    }

    #endregion
}
