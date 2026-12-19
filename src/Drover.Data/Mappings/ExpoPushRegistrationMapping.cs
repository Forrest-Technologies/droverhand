namespace Drover.Data.Mappings;

public sealed class ExpoPushRegistrationMapping : IEntityTypeConfiguration<ExpoPushRegistration>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<ExpoPushRegistration> builder)
    {
        builder.ToTable("expo_push_registrations");
        builder.HasKey(registration => registration.Id);
        builder.Property(registration => registration.Id).ValueGeneratedNever();
        builder.Property(registration => registration.Token).HasMaxLength(ExpoPushTokens.MaxLength);
        builder.Property(registration => registration.PendingTicketId).HasMaxLength(ExpoPushTokens.MaxTicketLength);
        builder.HasIndex(registration => new { registration.UserId, registration.InstallationId }).IsUnique();
        builder.HasIndex(registration => registration.Token).IsUnique();
        builder.HasOne<User>()
            .WithMany()
            .HasForeignKey(registration => registration.UserId)
            .OnDelete(DeleteBehavior.Cascade)
            .HasConstraintName("fk_expo_push_registrations_users_user_id");
    }

    #endregion
}
