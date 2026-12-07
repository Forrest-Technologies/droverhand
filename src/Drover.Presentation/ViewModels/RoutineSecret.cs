namespace Drover.Presentation.ViewModels;

/// <summary>The address and secret of a routine started by a call, as the dialog that shows the secret once holds them.</summary>
public sealed record RoutineSecret(string Address, string Secret);
