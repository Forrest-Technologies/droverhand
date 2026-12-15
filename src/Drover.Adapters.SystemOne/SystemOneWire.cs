namespace Drover.Adapters.SystemOne;

/// <summary>
/// The request and the answer of the state-and-questions API, the same for every kind but for how pictures go out.
/// Questions go out under names of this adapter's own (<c>q1</c>, <c>q2</c>, ...), which every provider accepts, and
/// come back under the caller's. No type of the wire leaves this project.
/// </summary>
internal static class SystemOneWire
{
    #region Constants

    /// <summary>The header a request on the <see cref="SystemOnePictureWire.Assets"/> wire opts in to images with.</summary>
    public const string AssetsHeaderName = "TypeSafe-Danger-Zone-Images";

    public const string AssetsHeaderValue = "true";

    public const string PngMediaType = "image/png";

    public const string JpegMediaType = "image/jpeg";

    #endregion

    #region Public Methods

    public static string WireName(int index) => $"q{index + 1}";

    /// <summary>
    /// The request for some of the questions: the whole state, each question under its wire name, and every picture
    /// of the request on the kind's picture wire. A request with no pictures is the same on every wire. On the assets
    /// wire each picture goes under a fresh reference made for this request alone; on the images wire the state names
    /// each picture by its place in the array.
    /// </summary>
    public static string Request(
        string model,
        DecisionRequest request,
        IReadOnlyList<(int Index, DecisionQuestion Question)> questions,
        SystemOnePictureWire pictureWire)
    {
        var state = new JsonObject();

        foreach (var (name, text) in request.State)
        {
            state[name] = text;
        }

        var asked = new JsonObject();

        foreach (var (index, question) in questions)
        {
            asked[WireName(index)] = Question(question);
        }

        var pictures = OrderedPictures(request);

        if (pictures.Count == 0)
        {
            return new JsonObject { ["model"] = model, ["state"] = state, ["questions"] = asked }.ToJsonString();
        }

        return pictureWire switch
        {
            SystemOnePictureWire.Assets => new JsonObject
            {
                ["model"] = model,
                ["state"] = state,
                ["questions"] = asked,
                ["assets"] = Assets(pictures, state),
            }.ToJsonString(),
            SystemOnePictureWire.Images => new JsonObject
            {
                ["model"] = model,
                ["images"] = Images(pictures, state),
                ["state"] = state,
                ["questions"] = asked,
            }.ToJsonString(),
            _ => throw new InvalidOperationException("A request with pictures was built for a kind that takes none."),
        };
    }

    /// <summary>
    /// The answers in a response, by wire name, and the input tokens it used. A question the provider refused, or
    /// answered with something that is not a probability from 0 to 1, has no entry. Null when the response is not
    /// this API at all.
    /// </summary>
    public static (Dictionary<string, DecisionResult> Answers, long InputTokens)? Read(JsonElement root, bool enveloped)
    {
        if (enveloped && root.ValueKind is JsonValueKind.Object && root.TryGetProperty("result", out var result))
        {
            root = result;
        }

        if (root.ValueKind is not JsonValueKind.Object || !root.TryGetProperty("answers", out var answers) || answers.ValueKind is not JsonValueKind.Object)
        {
            return null;
        }

        Dictionary<string, DecisionResult> read = [];

        foreach (var answer in answers.EnumerateObject())
        {
            if (Result(answer.Value) is { } parsed)
            {
                read[answer.Name] = parsed;
            }
        }

        return (read, InputTokens(root));
    }

    #endregion

    #region Private Methods

    /// <summary>The pictures in a fixed order, by state name, so a request is built the same way every time.</summary>
    private static List<KeyValuePair<string, DecisionPicture>> OrderedPictures(DecisionRequest request) =>
        [.. request.Pictures.OrderBy(picture => picture.Key, StringComparer.Ordinal)];

    // Each picture under a reference no one can guess, which the state holds as the picture's value.
    private static JsonObject Assets(List<KeyValuePair<string, DecisionPicture>> pictures, JsonObject state)
    {
        var assets = new JsonObject();

        foreach (var (name, picture) in pictures)
        {
            var reference = $"drv-{Guid.NewGuid():N}";
            state[name] = reference;
            assets[reference] = new JsonObject
            {
                ["type"] = "image",
                ["format"] = picture.MediaType == JpegMediaType ? "jpg" : "png",
                ["data_base64"] = Convert.ToBase64String(picture.Bytes),
            };
        }

        return assets;
    }

    // The pictures in order, and under each picture's name a phrase that says which one it is.
    private static JsonArray Images(List<KeyValuePair<string, DecisionPicture>> pictures, JsonObject state)
    {
        var images = new JsonArray();

        foreach (var (position, (name, picture)) in pictures.Index())
        {
            state[name] = $"picture {position + 1}";
            images.Add(Convert.ToBase64String(picture.Bytes));
        }

        return images;
    }

    private static JsonObject Question(DecisionQuestion question)
    {
        if (question.Locate)
        {
            return new JsonObject { ["type"] = "box", ["instructions"] = question.Text };
        }

        if (question.Choices.Count == 0)
        {
            return new JsonObject { ["type"] = "noul", ["instructions"] = question.Text };
        }

        var criteria = new JsonObject();

        foreach (var choice in question.Choices)
        {
            criteria[choice] = choice;
        }

        return new JsonObject { ["type"] = "choice", ["instructions"] = question.Text, ["criteria"] = criteria };
    }

    private static DecisionResult? Result(JsonElement answer)
    {
        if (answer.ValueKind is not JsonValueKind.Object || !answer.TryGetProperty("type", out var type))
        {
            return null;
        }

        return type.GetString() switch
        {
            "noul" when answer.TryGetProperty("noul", out var yes) && Probability(yes) is { } probability => new DecisionResult { Yes = probability },
            "choice" when answer.TryGetProperty("probabilities", out var probabilities) && Probabilities(probabilities) is { Count: > 0 } choices =>
                new DecisionResult { Choices = choices },
            "box" when answer.TryGetProperty("box", out var box) && Box(box, answer) is { } located => new DecisionResult { Box = located },
            _ => null,
        };
    }

    private static Dictionary<string, double>? Probabilities(JsonElement probabilities)
    {
        if (probabilities.ValueKind is not JsonValueKind.Object)
        {
            return null;
        }

        Dictionary<string, double> read = [];

        foreach (var choice in probabilities.EnumerateObject())
        {
            if (Probability(choice.Value) is not { } probability)
            {
                return null;
            }

            read[choice.Name] = probability;
        }

        return read;
    }

    // A box only when every edge is a fraction from 0 to 1 and the box has a width and a height; a confidence that is
    // not a fraction from 0 to 1 is no confidence.
    private static DecisionBox? Box(JsonElement box, JsonElement answer)
    {
        if (box.ValueKind is not JsonValueKind.Object
            || Edge(box, "left") is not { } left
            || Edge(box, "top") is not { } top
            || Edge(box, "right") is not { } right
            || Edge(box, "bottom") is not { } bottom
            || left >= right
            || top >= bottom)
        {
            return null;
        }

        var confidence = answer.TryGetProperty("confidence", out var given) ? Probability(given) : null;
        return new DecisionBox(left, top, right, bottom, confidence);
    }

    private static double? Edge(JsonElement box, string name) =>
        box.TryGetProperty(name, out var edge) ? Probability(edge) : null;

    private static double? Probability(JsonElement value) =>
        value.ValueKind is JsonValueKind.Number && value.TryGetDouble(out var number) && double.IsFinite(number) && number is >= 0 and <= 1
            ? number
            : null;

    private static long InputTokens(JsonElement root) =>
        root.TryGetProperty("usage", out var usage)
        && usage.ValueKind is JsonValueKind.Object
        && usage.TryGetProperty("input_tokens", out var tokens)
        && tokens.TryGetInt64(out var count)
            ? Math.Max(0, count)
            : 0;

    #endregion
}
