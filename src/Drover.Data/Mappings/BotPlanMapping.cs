namespace Drover.Data.Mappings;

public sealed class BotPlanMapping : IEntityTypeConfiguration<BotPlan>
{
    #region Public Methods

    public void Configure(EntityTypeBuilder<BotPlan> builder)
    {
        builder.ToTable("bot_plans");
        builder.HasKey(plan => new { plan.SpaceId, plan.BotId, plan.AudienceUserId });
        builder.Property(plan => plan.Content).HasJsonRecord(
            "'{\"goals\":[],\"upcoming\":[],\"loops\":[],\"ideas\":[]}'::jsonb");
        builder.Property(plan => plan.UpdatedAt).HasDefaultValueSql("now()");
        builder.WithinSpace<BotPlan, Bot>(nameof(BotPlan.BotId));
    }

    #endregion
}
