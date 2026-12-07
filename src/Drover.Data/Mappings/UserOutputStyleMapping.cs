namespace Drover.Data.Mappings;

public sealed class UserOutputStyleMapping : IEntityTypeConfiguration<UserOutputStyle>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<UserOutputStyle> builder)
    {
        builder.ToTable("user_output_styles");
        builder.HasKey(style => style.UserId);
        builder.Property(style => style.UserId).ValueGeneratedNever();
        builder.Property(style => style.Text).HasMaxLength(UserOutputStyle.MaxTextLength);
        builder.Property(style => style.UpdatedAt).HasDefaultValueSql("now()");
        builder.HasOne<User>()
            .WithOne()
            .HasForeignKey<UserOutputStyle>(style => style.UserId)
            .OnDelete(DeleteBehavior.Cascade)
            .HasConstraintName("fk_user_output_styles_users_user_id");
    }

    #endregion
}
