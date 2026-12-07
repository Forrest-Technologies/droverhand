namespace Drover.Data.Mappings;

public sealed class GitAccessMapping : IEntityTypeConfiguration<GitAccess>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<GitAccess> builder)
    {
        builder.ToTable("git_access", table =>
            table.HasCheckConstraint("ck_git_access_repositories", $"cardinality(repositories) <= {GitRules.MaxRepositories}"));
        builder.HasKey(access => new { access.SpaceId, access.GitAccountId, access.BotId });
        builder.Property(access => access.Repositories).HasDefaultValueSql("'{}'::text[]");
        builder.Property(access => access.GrantedAt).HasDefaultValueSql("now()");
        builder.HasEnumColumn(access => access.Access);
        builder.HasIndex(access => new { access.SpaceId, access.BotId });
        builder.WithinSpace<GitAccess, GitAccount>(nameof(GitAccess.GitAccountId)).OnDelete(DeleteBehavior.Cascade);
        builder.WithinSpace<GitAccess, Bot>(nameof(GitAccess.BotId));
        builder.ReferencesUser(nameof(GitAccess.GrantedByUserId));
    }

    #endregion
}
