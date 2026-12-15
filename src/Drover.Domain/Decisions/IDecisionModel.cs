namespace Drover.Domain.Decisions;

/// <summary>
/// A model that answers typed questions about a state with probabilities, and writes no text. Drover asks one to
/// judge a rule written as a sentence, and to pick the next small step of a plan on a person's own screen; either
/// answer is compared with numbers in code. The model is never the bot's model and is never given a tool. Its
/// answer to a rule can only narrow what a bot may do, and its pick on a screen is an action the tool gate decides
/// like any other (ADR 0050).
/// Provider failures surface as <see cref="ModelProviderException"/>.
/// </summary>
public interface IDecisionModel
{
    Task<DecisionAnswer> Decide(DecisionRequest request, CancellationToken cancellationToken);
}
