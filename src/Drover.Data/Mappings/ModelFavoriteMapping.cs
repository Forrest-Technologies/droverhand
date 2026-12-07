namespace Drover.Data.Mappings;

public sealed class ModelFavoriteMapping : IEntityTypeConfiguration<ModelFavorite>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<ModelFavorite> builder)
    {
        // Always one person's own: never the space's shared audience.
        builder.ToTable(
            "model_favorites",
            table => table.HasCheckConstraint(
                "ck_model_favorites_one_person",
                "audience_user_id <> '00000000-0000-0000-0000-000000000000'::uuid"));
        builder.HasKey(favorite => new { favorite.SpaceId, favorite.AudienceUserId, favorite.ModelConnectionId, favorite.Model });
        builder.Property(favorite => favorite.Model).HasMaxLength(FieldLimits.ModelName);
        builder.Property(favorite => favorite.CreatedAt).HasDefaultValueSql("now()");

        // A removed connection takes its favorites with it. The key carries the space, as every key between space tables does.
        builder.WithinSpace<ModelFavorite, ModelConnection>(
            nameof(ModelFavorite.ModelConnectionId),
            onDelete: DeleteBehavior.Cascade);
    }

    #endregion
}
