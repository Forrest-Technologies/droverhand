namespace Drover.Data.Mappings;

public sealed class GitAccountMapping : IEntityTypeConfiguration<GitAccount>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<GitAccount> builder)
    {
        builder.ToTable("git_accounts", table =>
        {
            table.HasCheckConstraint("ck_git_accounts_login", $"login ~ '{GitRules.LoginPattern}'");
            table.HasCheckConstraint("ck_git_accounts_host", "host ~ '^[a-z][a-z0-9_]{0,31}$'");
        });
        builder.HasKey(account => account.Id);
        builder.Property(account => account.Id).ValueGeneratedNever();
        builder.Property(account => account.Host).HasMaxLength(32);
        builder.Property(account => account.ExternalId).HasMaxLength(64);
        builder.Property(account => account.Login).HasMaxLength(GitRules.MaxLoginCharacters);
        builder.Property(account => account.Label).HasMaxLength(GitRules.MaxLabelCharacters);
        builder.Property(account => account.ConnectedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(account => account.Kind);
        builder.HasAlternateKey(account => new { account.SpaceId, account.Id });

        // A space connects an account through the host's app once. A person's token for an account is theirs alone,
        // so two people may each connect the same account with their own token.
        builder.HasIndex(account => new { account.SpaceId, account.Host, account.ExternalId })
            .IsUnique()
            .HasFilter("token_secret_id IS NULL")
            .HasDatabaseName("ix_git_accounts_space_id_host_external_id");
        builder.HasIndex(account => new { account.SpaceId, account.Host, account.ExternalId, account.ConnectedByUserId })
            .IsUnique()
            .HasFilter("token_secret_id IS NOT NULL")
            .HasDatabaseName("ix_git_accounts_space_id_host_external_id_connected_by_user_id");
        builder.ReferencesUser(nameof(GitAccount.ConnectedByUserId));
    }

    #endregion
}
