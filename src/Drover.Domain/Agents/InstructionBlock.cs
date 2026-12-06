namespace Drover.Domain.Agents;

/// <summary>
/// One block of a space's instructions, as a run was given it. The name is what the run's activity records; the text
/// reaches the model only. Neither grants anything.
/// </summary>
public sealed record InstructionBlock(string Name, string Text);
