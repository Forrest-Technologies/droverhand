namespace Drover.Domain.Decisions;

/// <summary>
/// What a decision model is asked: a state made of named pieces of text, and the questions to answer about it. Each
/// question is answered on its own. <see cref="Pictures"/> puts pictures in the state: each key is a state name, and
/// the picture is what the state holds under that name, replacing any text of the same name. Questions refer to a
/// picture by its state name in backticks, as they do to text. Only a provider that reads pictures
/// (<see cref="IDecisionModelProvider.ReadsPictures"/>) is sent one; any other refuses the request before sending it.
/// </summary>
public sealed record DecisionRequest(IReadOnlyDictionary<string, string> State, IReadOnlyList<DecisionQuestion> Questions)
{
    #region Properties

    public IReadOnlyDictionary<string, DecisionPicture> Pictures { get; init; } = new Dictionary<string, DecisionPicture>();

    #endregion
}

/// <summary>
/// One question. With no choices it is a yes or no question; with choices, the model picks one of them. With
/// <see cref="Locate"/>, it asks where something is in a picture: it has no choices, its text says what to find and
/// names the picture, and its answer is a <see cref="DecisionBox"/>. Only a provider that locates
/// (<see cref="IDecisionModelProvider.LocatesInPictures"/>) is sent one. The name is how its answer is found.
/// </summary>
public sealed record DecisionQuestion(string Name, string Text)
{
    #region Properties

    public IReadOnlyList<string> Choices { get; init; } = [];

    public bool Locate { get; init; }

    #endregion
}

/// <summary>
/// A picture in a request: its bytes and its media type, <c>image/png</c> or <c>image/jpeg</c>. It prints only its
/// size, so a picture never reaches a log.
/// </summary>
public sealed record DecisionPicture(byte[] Bytes, string MediaType)
{
    #region Overrides

    public override string ToString() => $"a picture of {Bytes.Length} bytes";

    #endregion
}

/// <summary>The answers, by question name, and the input tokens the request used.</summary>
public sealed record DecisionAnswer(IReadOnlyDictionary<string, DecisionResult> Answers, long InputTokens);

/// <summary>
/// The answer to one question: the probability of yes for a yes or no question, the probability of each choice for
/// a question with choices, or the box around what a locate question asked for.
/// </summary>
public sealed record DecisionResult
{
    #region Properties

    public double? Yes { get; init; }

    public IReadOnlyDictionary<string, double> Choices { get; init; } = new Dictionary<string, double>();

    public DecisionBox? Box { get; init; }

    #endregion
}

/// <summary>
/// Where something is in a picture: each edge a fraction from 0 to 1 of the picture's width or height, from its top
/// left corner, with <see cref="Left"/> before <see cref="Right"/> and <see cref="Top"/> above <see cref="Bottom"/>.
/// <see cref="Confidence"/> is from 0 to 1, or null when the provider gave none. A box comes back even when the thing
/// is not in the picture, so a caller that needs to know asks a yes or no question beside it.
/// </summary>
public sealed record DecisionBox(double Left, double Top, double Right, double Bottom, double? Confidence);
