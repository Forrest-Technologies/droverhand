namespace Drover.Data.Mappings;

public sealed class ConnectorMapping : IEntityTypeConfiguration<Connector>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<Connector> builder)
    {
        builder.ToTable(
            "connectors",
            table =>
            {
                table.HasCheckConstraint("ck_connectors_one_person", "audience_user_id <> sys.everyone()");
                table.HasCheckConstraint(
                    "ck_connectors_name",
                    "char_length(name) <= 64 AND name !~ '[[:cntrl:]]' AND (paired_at IS NULL OR char_length(name) >= 1)");
                table.HasCheckConstraint(
                    "ck_connectors_folders",
                    "jsonb_typeof(folders) = 'array' AND jsonb_array_length(folders) <= 16");
                table.HasCheckConstraint(
                    "ck_connectors_agents",
                    "jsonb_typeof(agents) = 'array' AND jsonb_array_length(agents) <= 16");
            });

        builder.HasKey(connector => connector.Id);
        builder.Property(connector => connector.Id).ValueGeneratedNever();
        builder.Property(connector => connector.Name).HasMaxLength(64).HasDefaultValue(string.Empty);
        builder.Property(connector => connector.Platform).HasMaxLength(64).HasDefaultValue(string.Empty);
        builder.Property(connector => connector.Version).HasMaxLength(64);
        builder.Property(connector => connector.Folders).HasJsonRecord("'[]'::jsonb");
        builder.Property(connector => connector.Agents).HasJsonRecord("'[]'::jsonb");
        builder.Property(connector => connector.Screen).HasJsonRecord(defaultSql: null);
        builder.Property(connector => connector.AllowRoutines).HasDefaultValue(false);
        builder.Property(connector => connector.AllowShared).HasDefaultValue(false);
        builder.Property(connector => connector.OnlyChosenBots).HasDefaultValue(false);
        builder.Property(connector => connector.PairingCodeHash).HasMaxLength(64);
        builder.Property(connector => connector.CreatedAt).HasDefaultValueSql("now()");

        builder.HasAlternateKey(connector => new { connector.SpaceId, connector.Id, connector.AudienceUserId });

        builder.HasIndex(connector => connector.PairingCodeHash)
            .IsUnique()
            .HasFilter("pairing_code_hash IS NOT NULL")
            .HasDatabaseName("ux_connectors_pairing_code_hash");

        builder.HasOne<Membership>()
            .WithMany()
            .HasForeignKey(connector => new { connector.SpaceId, connector.AudienceUserId })
            .HasPrincipalKey(membership => new { membership.SpaceId, membership.UserId })
            .OnDelete(DeleteBehavior.Cascade)
            .HasConstraintName("fk_connectors_memberships_space_id_audience_user_id");
    }

    #endregion
}
