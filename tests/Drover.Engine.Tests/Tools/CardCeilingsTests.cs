namespace Drover.Engine.Tests.Tools;

public sealed class CardCeilingsTests
{
    #region Public Methods

    [Fact]
    public void Every_default_in_CardLimits_has_a_policy_rule_with_that_value()
    {
        var defaults = typeof(CardLimits)
            .GetFields(BindingFlags.Public | BindingFlags.Static)
            .Where(field => field.Name.StartsWith("Default", StringComparison.Ordinal))
            .ToDictionary(field => field.Name, field => (int)field.GetRawConstantValue()!);
        (string Default, string Rule)[] mappings =
        [
            (nameof(CardLimits.DefaultMaxCardsPerReply), nameof(DeploymentPolicy.MaxCardsPerReply)),
            (nameof(CardLimits.DefaultMaxCardBytes), nameof(DeploymentPolicy.MaxCardBytes)),
            (nameof(CardLimits.DefaultMaxReplies), nameof(DeploymentPolicy.MaxCardReplies)),
            (nameof(CardLimits.DefaultMaxChoices), nameof(DeploymentPolicy.MaxCardChoices)),
            (nameof(CardLimits.DefaultMaxChoiceOptions), nameof(DeploymentPolicy.MaxCardChoices)),
            (nameof(CardLimits.DefaultMaxFields), nameof(DeploymentPolicy.MaxCardFormFields)),
            (nameof(CardLimits.DefaultMaxChecklistItems), nameof(DeploymentPolicy.MaxCardChecklistItems)),
            (nameof(CardLimits.DefaultMaxTableColumns), nameof(DeploymentPolicy.MaxCardTableColumns)),
            (nameof(CardLimits.DefaultMaxTableRows), nameof(DeploymentPolicy.MaxCardTableRows)),
            (nameof(CardLimits.DefaultMaxBoardFigures), nameof(DeploymentPolicy.MaxCardBoardFigures)),
            (nameof(CardLimits.DefaultMaxBoardStates), nameof(DeploymentPolicy.MaxCardBoardStates)),
            (nameof(CardLimits.DefaultMaxBoardRows), nameof(DeploymentPolicy.MaxCardBoardRows)),
        ];

        mappings.Select(mapping => mapping.Default).Should().BeEquivalentTo(defaults.Keys);
        var policy = new DeploymentPolicy();
        foreach (var (defaultName, ruleName) in mappings)
        {
            var rule = DeploymentPolicy.Rules.SingleOrDefault(candidate => candidate.Name == ruleName);
            rule.Should().NotBeNull($"{defaultName} is enforced by {ruleName}");
            rule!.Read(policy).Should().Be(defaults[defaultName]);
            rule.Read(DeploymentPolicy.Hosted).Should().Be(defaults[defaultName]);
        }
    }

    #endregion
}
