namespace Drover.Agents.Governance;

/// <summary>
/// Replaces orphaned DSML invocations that have lost their enclosing calls marker before the framework streams or
/// stores them. The text is never interpreted as a call. Complete envelopes stay intact for the retry presentation.
/// </summary>
public sealed class UnusableToolText(IChatClient inner) : DelegatingChatClient(inner)
{
    #region Overrides

    public override async Task<ChatResponse> GetResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        var response = await base.GetResponseAsync(messages, options, cancellationToken);

        foreach (var message in response.Messages)
        {
            message.Contents = Filter(message.Contents);
        }

        return response;
    }

    public override async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(
        IEnumerable<ChatMessage> messages,
        ChatOptions? options = null,
        [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        var filter = new TextFilter();
        ChatResponseUpdate? last = null;

        await foreach (var update in base.GetStreamingResponseAsync(messages, options, cancellationToken))
        {
            last = update;
            update.Contents = Filter(update.Contents, filter, update.FinishReason is not null);
            yield return update;
        }

        if (filter.Complete() is { Length: > 0 } left)
        {
            yield return new ChatResponseUpdate(last?.Role, [new TextContent(left)])
            {
                MessageId = last?.MessageId,
                ResponseId = last?.ResponseId,
                ModelId = last?.ModelId,
                CreatedAt = last?.CreatedAt,
                AuthorName = last?.AuthorName,
            };
        }
    }

    #endregion

    #region Text Filtering

    private static List<AIContent> Filter(IList<AIContent> contents)
    {
        var filter = new TextFilter();
        var filtered = Filter(contents, filter, complete: false);

        if (filter.Complete() is { Length: > 0 } left)
        {
            filtered.Add(new TextContent(left));
        }

        return filtered;
    }

    private static List<AIContent> Filter(IList<AIContent> contents, TextFilter filter, bool complete)
    {
        List<AIContent> filtered = [];
        var lastText = -1;

        if (complete)
        {
            for (var index = contents.Count - 1; index >= 0; index--)
            {
                if (contents[index] is TextContent)
                {
                    lastText = index;
                    break;
                }
            }

            if (lastText < 0 && filter.Complete() is { Length: > 0 } before)
            {
                filtered.Add(new TextContent(before));
            }
        }

        for (var index = 0; index < contents.Count; index++)
        {
            var content = contents[index];

            if (content is not TextContent text)
            {
                filtered.Add(content);
                continue;
            }

            if (filter.Push(text.Text) is { Length: > 0 } safe)
            {
                filtered.Add(safe == text.Text ? text : new TextContent(safe) { Annotations = text.Annotations });
            }

            if (complete && index == lastText && filter.Complete() is { Length: > 0 } after)
            {
                filtered.Add(new TextContent(after));
            }
        }

        return filtered;
    }

    #endregion

    #region Nested Types

    private sealed class TextFilter
    {
        #region Private Fields

        private const string Replacement = "[The model returned an unusable tool request.]";

        private const int MaxHeldRequestCharacters = 65_536;

        private static readonly string[] requestOpeners =
        [
            "<\uFF5CDSML\uFF5Cinvoke",
            "<|DSML|invoke",
        ];

        private static readonly string[] envelopeOpeners =
        [
            "<\uFF5CDSML\uFF5Ccalls>",
            "<\uFF5CDSML\uFF5Cfunction_calls>",
            "<|DSML|calls>",
            "<|DSML|function_calls>",
        ];

        private static readonly string[] openers = [.. requestOpeners, .. envelopeOpeners];

        private readonly StringBuilder candidate = new();

        private readonly StringBuilder heldRequest = new();

        private string[]? closes;

        private int[]? closeProgress;

        private bool heldRequestOverflow;

        private string? envelopeClose;

        private int envelopeCloseProgress;

        private char codeDelimiterCharacter;

        private int codeDelimiterLength;

        private bool codeFence;

        private char pendingDelimiterCharacter;

        private int pendingDelimiterLength;

        private bool pendingDelimiterCanFence;

        private bool pendingFenceClose;

        private int lineIndent;

        private bool lineHasContent;

        #endregion

        #region Public Methods

        public string Push(string text)
        {
            var safe = new StringBuilder();
            var index = 0;

            while (index < text.Length)
            {
                if (pendingFenceClose)
                {
                    if (text[index] is '\r' or '\n')
                    {
                        CloseCode();
                    }
                    else if (text[index] is not ' ' and not '\t')
                    {
                        pendingFenceClose = false;
                    }
                }

                if (pendingDelimiterLength > 0 && text[index] != pendingDelimiterCharacter)
                {
                    ApplyCodeDelimiter(text[index]);
                }

                if (envelopeClose is not null)
                {
                    var value = text[index++];
                    AppendSafe(safe, value);
                    envelopeCloseProgress = value == envelopeClose[envelopeCloseProgress]
                        ? envelopeCloseProgress + 1
                        : value == envelopeClose[0] ? 1 : 0;

                    if (envelopeCloseProgress == envelopeClose.Length)
                    {
                        envelopeClose = null;
                        envelopeCloseProgress = 0;
                    }

                    continue;
                }

                if (closes is not null && closeProgress is not null)
                {
                    var value = text[index++];

                    if (heldRequest.Length < MaxHeldRequestCharacters)
                    {
                        heldRequest.Append(value);
                    }
                    else
                    {
                        heldRequestOverflow = true;
                    }

                    for (var closeIndex = 0; closeIndex < closes.Length; closeIndex++)
                    {
                        var close = closes[closeIndex];
                        closeProgress[closeIndex] = value == close[closeProgress[closeIndex]]
                            ? closeProgress[closeIndex] + 1
                            : value == close[0] ? 1 : 0;

                        if (closeProgress[closeIndex] == close.Length)
                        {
                            safe.Append(ReplaceRequest());
                            break;
                        }
                    }

                    continue;
                }

                if (candidate.Length > 0)
                {
                    candidate.Append(text[index++]);
                    ResolveCandidate(safe);
                    continue;
                }

                if (codeDelimiterLength == 0 && text[index] == '<')
                {
                    candidate.Append(text[index++]);
                    continue;
                }

                AppendSafe(safe, text[index++]);
            }

            return safe.ToString();
        }

        public string Complete()
        {
            if (pendingDelimiterLength > 0)
            {
                ApplyCodeDelimiter(null);
            }

            if (pendingFenceClose)
            {
                CloseCode();
            }

            if (closes is not null)
            {
                return TakeUnclosedRequest();
            }

            var left = candidate.ToString();
            candidate.Clear();
            return left;
        }

        #endregion

        #region Private Methods

        private void ResolveCandidate(StringBuilder safe)
        {
            var written = candidate.ToString();
            var envelope = envelopeOpeners.FirstOrDefault(value => value.Equals(written, StringComparison.Ordinal));

            if (envelope is not null)
            {
                safe.Append(written);
                candidate.Clear();
                envelopeClose = envelope.Replace("<", "</", StringComparison.Ordinal);
                envelopeCloseProgress = 0;
                return;
            }

            var request = requestOpeners.FirstOrDefault(value =>
                written.Length > value.Length
                && written.StartsWith(value, StringComparison.Ordinal)
                && written[value.Length] is '>' or '/' or ' ' or '\t' or '\r' or '\n');

            if (request is not null)
            {
                heldRequest.Append(written);
                candidate.Clear();
                var bar = request[1];
                closes =
                [
                    $"</{bar}DSML{bar}calls>",
                    $"</{bar}DSML{bar}function_calls>",
                ];
                closeProgress = [0, 0];
                return;
            }

            if (openers.Any(value => value.StartsWith(written, StringComparison.Ordinal)))
            {
                return;
            }

            var first = candidate[0];
            candidate.Remove(0, 1);
            AppendSafe(safe, first);

            while (candidate.Length > 0 && !openers.Any(value => value.StartsWith(candidate.ToString(), StringComparison.Ordinal)))
            {
                first = candidate[0];
                candidate.Remove(0, 1);
                AppendSafe(safe, first);
            }
        }

        private string ReplaceRequest()
        {
            heldRequest.Clear();
            heldRequestOverflow = false;
            closes = null;
            closeProgress = null;
            return Replacement;
        }

        private string TakeUnclosedRequest()
        {
            var left = heldRequestOverflow ? Replacement : heldRequest.ToString();
            heldRequest.Clear();
            heldRequestOverflow = false;
            closes = null;
            closeProgress = null;
            return left;
        }

        private void AppendSafe(StringBuilder safe, char value)
        {
            safe.Append(value);

            if (value is '`' or '~')
            {
                if (pendingDelimiterLength == 0)
                {
                    pendingDelimiterCharacter = value;
                    pendingDelimiterCanFence = !lineHasContent && lineIndent <= 3;
                }

                pendingDelimiterLength++;
                return;
            }

            UpdateLine(value);
        }

        private void ApplyCodeDelimiter(char? following)
        {
            if (codeDelimiterLength == 0)
            {
                if (pendingDelimiterCanFence && pendingDelimiterLength >= 3)
                {
                    codeDelimiterCharacter = pendingDelimiterCharacter;
                    codeDelimiterLength = pendingDelimiterLength;
                    codeFence = true;
                }
                else if (pendingDelimiterCharacter == '`')
                {
                    codeDelimiterCharacter = pendingDelimiterCharacter;
                    codeDelimiterLength = pendingDelimiterLength;
                    codeFence = false;
                }
            }
            else if (codeFence && pendingDelimiterCharacter == codeDelimiterCharacter
                && pendingDelimiterCanFence && pendingDelimiterLength >= codeDelimiterLength)
            {
                if (following is null or '\r' or '\n')
                {
                    CloseCode();
                }
                else if (following is ' ' or '\t')
                {
                    pendingFenceClose = true;
                }
            }
            else if (!codeFence && pendingDelimiterCharacter == codeDelimiterCharacter
                && pendingDelimiterLength == codeDelimiterLength)
            {
                CloseCode();
            }

            lineHasContent = true;
            pendingDelimiterCharacter = default;
            pendingDelimiterLength = 0;
            pendingDelimiterCanFence = false;
        }

        private void CloseCode()
        {
            codeDelimiterCharacter = default;
            codeDelimiterLength = 0;
            codeFence = false;
            pendingFenceClose = false;
        }

        private void UpdateLine(char value)
        {
            if (value is '\r' or '\n')
            {
                lineIndent = 0;
                lineHasContent = false;
                return;
            }

            if (!lineHasContent && value == ' ')
            {
                lineIndent++;
                return;
            }

            lineHasContent = true;
        }

        #endregion
    }

    #endregion
}
