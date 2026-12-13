namespace Drover.Native.Pages;

/// <summary>
/// The gallery's samples of the conversation workspace: the crew list, the side chats, a conversation, and the
/// composer. Every name, message, and state here is a sample; nothing is read from a server.
/// </summary>
internal static class ChatSamples
{
    #region Private Fields

    private static readonly Guid lead = Guid.Parse("00000000-0000-7000-8000-000000000011");

    private static readonly Guid helper = Guid.Parse("00000000-0000-7000-8000-000000000012");

    private static readonly Guid second = Guid.Parse("00000000-0000-7000-8000-000000000013");

    private static readonly Guid connection = Guid.Parse("00000000-0000-7000-8000-000000000014");

    private static readonly Guid sampleRun = Guid.Parse("00000000-0000-7000-8000-000000000015");

    private static readonly Guid sampleStrongerRun = Guid.Parse("00000000-0000-7000-8000-000000000016");

    private static readonly Guid sampleQuestion = Guid.Parse("00000000-0000-7000-8000-000000000017");

    private static readonly Guid sampleEdited = Guid.Parse("00000000-0000-7000-8000-000000000018");

    private static readonly Guid sampleSecondReply = Guid.Parse("00000000-0000-7000-8000-000000000019");

    private static readonly Guid sampleThirdReply = Guid.Parse("00000000-0000-7000-8000-00000000001a");

    private static readonly BotSummary[] crew =
    [
        new(lead, "Sample lead bot", "sample-lead", "Sample instructions", connection, "sample-model", "active"),
        new(helper, "Sample helper bot", "sample-helper", "Sample instructions", connection, "sample-model", "active", lead),
        new(second, "Sample paused bot", "sample-paused", "Sample instructions", connection, "sample-model", "paused", lead),
    ];

    #endregion

    #region Public Methods

    public static IEnumerable<GallerySection> Sections() =>
    [
        new("Crew list", "Each bot under the one that manages it. A head is lit while its bot works, and a word says what a bot has for you.", () =>
        [
            Wide(new CrewList
            {
                Crew = CrewTree.From(crew),
                SelectedId = lead,
                Working = ImmutableHashSet.Create(helper),
                ForYou = new Dictionary<Guid, Attention> { [lead] = Attention.WaitingForYou, [second] = Attention.New },
                Handoffs = new Dictionary<Guid, Handoff> { [helper] = Handoff.Working },
            }),
        ]),
        new("Side chats", "Separate conversations with the same bot. The open one is framed.", () =>
        [
            Wide(new SideChatList
            {
                Chats =
                [
                    new(lead, "Sample side chat about a draft", "/dev/gallery", "Sample lead bot", BotIdentity.Hue(lead), false),
                    new(helper, "Sample side chat that is working", "/dev/gallery", "Sample lead bot", BotIdentity.Hue(lead), true, Attention.New),
                ],
                SelectedId = lead,
            }),
        ]),
        new("Conversation", "A person's words on their side, a bot speaking from its head, set the way the theme in use sets a conversation: a document beside the head's plate, or bubbles under a small head. Only the bot's live state is lit.", () =>
        [
            Tall(new MessageList { Model = Conversation(writing: true) }),
        ]),
        new("A long conversation", "The newest messages are on the page, and the rest are shown as the reader scrolls back to them. With the keyboard, \"Show earlier messages\" above the page does the same.", () =>
        [
            Tall(new MessageList { Model = Conversation(writing: false, exchanges: 60) }),
        ]),
        new("Jump to latest", "Scroll up in the sample conversation, then start and finish a reply below.", () =>
        [
            JumpSample(),
        ]),
        new("Older replies and the newest", "The newest reply keeps its actions in view. An older reply shows its own after a press on its words or its name, or while the keyboard's focus is in it.", () =>
        [
            Tall(new MessageList { Model = Finished() }),
        ]),
        new("The bot thinking", "Before any of its words arrive, the bot's head breathes beside one word for what it is doing.", () =>
        [
            Fitting(new MessageList { Model = Thinking() }),
        ]),
        new("A turn of two messages", "Words further on in a turn hang under its first, in line with them, without a head of their own.", () =>
        [
            Fitting(new MessageList { Model = Turn() }),
        ]),
        new("Status line", "The current model, the working state, and the latest reply’s usage. The model and figures are samples.", () =>
        [
            Wide(ComposerAndStatus(new() { BotName = "Sample lead bot", Running = true }, Status(true, false))),
            Wide(ComposerAndStatus(new() { BotName = "Sample lead bot", Running = false }, Status(false, true))),
            Wide(ComposerAndStatus(new() { BotName = "Sample lead bot", Running = false }, Status(false, false))),
        ]),
        new("A reply's reasoning and sources", "Reasoning stays closed until opened; while it arrives the bot's head breathes and the section's edge is lit. Sources sit under the words and open outside the app.", () =>
        [
            Fitting(new MessageList { Model = Reasoned() }),
        ]),
        new("A reply's usage", "Each finished reply has one action beside copy, which opens what the reply used. Nothing about it is written under the reply.", () =>
        [
            Fitting(new MessageList { Model = WrittenBy() }),
        ]),
        new("Versions of a message and a reply", "The person may edit their last message or ask for another reply. Earlier versions stay one step away, and the switch says which one is shown.", () =>
        [
            Fitting(new MessageList { Model = Versions() }),
        ]),
        new("A reply that failed", "What failed in a sentence, one way forward, and the server's report for whoever needs it.", () =>
        [
            Wide(new FailureLine { Cause = FailureCause.ModelUnreachable, BotName = "Sample lead bot", Reported = "sample_error: A sample report from the server." }),
        ]),
        new("Composer", "Enter sends. While a bot works, Stop stands where Send was.", () =>
        [
            Wide(new Composer { Model = new() { BotName = "Sample lead bot" } }),
            Wide(new Composer { Model = new() { BotName = "Sample lead bot", Running = true } }),
            Wide(new Composer
            {
                Model = new()
                {
                    BotName = "Sample lead bot",
                    Text = "A sample message with files",
                    Attachments =
                    [
                        new(lead, "sample-notes.txt", 2048, UploadPhase.Ready, 100),
                        new(helper, "sample-upload.pdf", 4096, UploadPhase.Uploading, 40),
                        new(second, "sample-refused.bin", 8192, UploadPhase.Failed, 0, FileRefusal.TooLarge),
                    ],
                },
            }),
        ]),
        new("Choosing a conversation's model", "Select the model in the status bar to see the available sample models.", () =>
        [
            Wide(ComposerAndStatus(ChoosingModel(), Status(false, false))),
        ]),
    ];

    /// <summary>A sample conversation of the given length, for looking at and for measuring the list.</summary>
    public static MessageListViewModel Conversation(bool writing, int exchanges = 1)
    {
        List<ChatMessage> messages = [];
        for (var index = 0; index < exchanges; index++)
        {
            messages.Add(new($"sample-question-{index}", true, $"Sample question number {index + 1} about the yard."));
            messages.Add(new($"sample-answer-{index}", false, Answer, Streaming: writing && index == exchanges - 1));
        }

        var list = new MessageListViewModel { BotName = "Sample lead bot", BotHue = BotIdentity.Hue(lead), Messages = messages };
        list.Update();
        return list;
    }

    /// <summary>A sample conversation of two finished exchanges, so one reply is the newest and one is older.</summary>
    public static MessageListViewModel Finished()
    {
        List<ChatMessage> messages =
        [
            new("sample-older-question", true, "A first sample question."),
            new("sample-older-answer", false, "A sample answer that is no longer the newest.") { RunId = sampleRun, EndsReply = true, FinishesReply = true, Model = "sample-vendor/sample-model" },
            new("sample-newest-question", true, "A second sample question."),
            new("sample-newest-answer", false, "A sample answer, the newest one.") { RunId = sampleStrongerRun, EndsReply = true, FinishesReply = true, Model = "sample-vendor/sample-model" },
        ];

        return Sample(messages);
    }

    /// <summary>A sample answer that holds code in two languages, to show a block's label and each kind of token.</summary>
    public static MessageListViewModel Code()
    {
        const string Answer = """
            A sample answer with code.

            ```py
            # A sample, to show each kind of token.
            def total(prices, tax=0.2):
                label = "Sample total"
                return {label: sum(prices) * (1 + tax)}
            ```

            ```json
            {"sample": true, "count": 3, "name": "Sample"}
            ```
            """;
        List<ChatMessage> messages =
        [
            new("sample-code-question", true, "A sample question about code."),
            new("sample-code-answer", false, Answer) { RunId = sampleRun, EndsReply = true, FinishesReply = true, Model = "sample-vendor/sample-model" },
        ];

        return Sample(messages);
    }

    /// <summary>A sample conversation whose bot is thinking and has not begun to answer.</summary>
    public static MessageListViewModel Thinking()
    {
        List<ChatMessage> messages = [new("sample-waiting-question", true, "A sample question the bot is thinking about.")];
        return Sample(messages, thinking: true);
    }

    /// <summary>
    /// A sample turn at work: the bot reasoned, said a few words, one sample tool finished and a second one runs, so the
    /// live edge shows a trail, the tool in words, and its chip.
    /// </summary>
    public static MessageListViewModel Working()
    {
        List<ChatMessage> messages =
        [
            new("sample-working-question", true, "A sample question that needs a tool."),
            new("sample-working-answer", false, "A sample first answer, before the tools.")
            {
                RunId = sampleStrongerRun,
                Reasoning = "A sample of reasoning.",
                Tools = [SampleTool(ToolPhase.Done, "Ran sample_tool"), SampleTool(ToolPhase.Running, "Running sample_tool")],
            },
        ];

        var list = Sample(messages);
        list.Working = true;
        list.Update();
        return list;
    }

    /// <summary>
    /// A sample finished turn whose work stands in one ledger above its answer (reasoning, two commands, a tool), with
    /// one call that stays a card under the answer.
    /// </summary>
    public static MessageListViewModel Work()
    {
        IReadOnlyList<ChatMessage> messages =
        [
            new("sample-work-question", true, "A sample question that takes some work."),
            new("sample-work-steps", false, string.Empty)
            {
                RunId = sampleStrongerRun,
                Reasoning = "A sample of reasoning before the work.",
                Tools =
                [
                    SampleCommand("ls sample", "sample-notes.txt\nsample-plan.md\n", 0),
                    SampleCommand("cat sample-missing.txt", "cat: sample-missing.txt: No such file or directory\n", 1),
                    SampleTool(ToolPhase.Done, "Ran sample_tool") with { Arguments = """{"sample":"value"}""", Result = """{"sample":"result"}""", ResultLanguage = "json", DurationMs = 400 },
                ],
            },
            new("sample-work-answer", false, "A sample answer after the work.")
            {
                RunId = sampleStrongerRun,
                Tools = [SampleTool(ToolPhase.Done, "Remembered a sample note") with { NoteId = Guid.CreateVersion7(), NoteText = "A sample note", Result = "A sample note" }],
                EndsReply = true,
                FinishesReply = true,
                Model = "sample-vendor/sample-model",
            },
        ];

        return Sample(messages.InTurns());
    }

    /// <summary>A sample turn of two messages after an older reply that holds a link.</summary>
    public static MessageListViewModel Turn()
    {
        List<ChatMessage> messages =
        [
            new("sample-link-question", true, "A first sample question."),
            new("sample-link-answer", false, "A sample answer with [a sample link](https://sample.example/page) in it.")
            {
                RunId = sampleRun,
                EndsReply = true,
                FinishesReply = true,
            },
            new("sample-turn-question", true, "A second sample question."),
            new("sample-turn-first", false, "The first sample message of a turn.") { RunId = sampleStrongerRun },
            new("sample-turn-second", false, "A second, longer sample message of the same turn, which goes on for a while.")
            {
                RunId = sampleStrongerRun,
                ContinuesTurn = true,
                EndsReply = true,
                FinishesReply = true,
                Model = "sample-vendor/sample-model",
            },
        ];

        return Sample(messages);
    }

    /// <summary>A sample status line: the bot thinking, a finished reply by a sample model with sample figures, or a new conversation.</summary>
    public static ConversationStatusViewModel Status(bool working, bool finished)
    {
        List<ChatMessage> messages = finished
            ? [new("sample-status-answer", false, "A sample answer.") { RunId = sampleRun, EndsReply = true, Model = "sample-vendor/sample-model" }]
            : [];

        // A sample: the gallery reads no usage, so the figures are the ones written here.
        var status = new ConversationStatusViewModel();
        status.Show(
            new(messages, working, Thinking: working, Model: "sample-vendor/sample-model"),
            SampleUsage,
            Log.For<ConversationStatus>());
        return status;
    }

    // A sample conversation with the sample bot, the sample model and sample figures: the gallery reads no usage.
    private static StackPanel JumpSample()
    {
        var model = Conversation(writing: false, exchanges: 12);
        var sample = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        sample.Children.Add(Tall(new MessageList { Model = model }));
        var action = new Button { Content = "Start sample reply" };
        action.Click += (_, _) =>
        {
            var last = model.Messages[^1];
            var writing = !last.Streaming;
            var text = writing ? "Sample reply in progress." : Answer;
            model.Messages = [.. model.Messages.SkipLast(1), last with { Text = text, Streaming = writing }];
            model.Update();
            action.Content = writing ? "Finish sample reply" : "Start sample reply";
        };
        sample.Children.Add(action);
        return sample;
    }

    private static MessageListViewModel Sample(IReadOnlyList<ChatMessage> messages, bool thinking = false)
    {
        var list = new MessageListViewModel
        {
            BotName = "Sample lead bot",
            BotHue = BotIdentity.Hue(lead),
            Messages = messages,
            Thinking = thinking,
            Model = "sample-vendor/sample-model",
            LoadUsage = SampleUsage,
        };
        list.Update();
        return list;
    }

    private static ToolCard SampleCommand(string command, string printed, int exitCode) =>
        new(
            Guid.CreateVersion7(),
            exitCode is 0 ? ToolPhase.Done : ToolPhase.Failed,
            "Ran a command",
            "run a command",
            command,
            new System.Text.Json.Nodes.JsonObject { ["command"] = command }.ToJsonString(),
            true,
            null,
            exitCode,
            [new(exitCode is 0 ? "stdout" : OutputWords.ErrorStream, printed)])
        {
            Tool = "sandbox.run",
            DurationMs = 1200,
        };

    private static ToolCard SampleTool(ToolPhase phase, string label) =>
        new(Guid.CreateVersion7(), phase, label, "run sample_tool", "sample", "{}", true, null, null, []) { Tool = "sample.tool" };

    private static Task<RunUsageDetail> SampleUsage(Guid runId) =>
        Task.FromResult(new RunUsageDetail(runId, "USD", new(0.02m, 1_040, 200), null));

    public static StackPanel ComposerAndStatus(ComposerViewModel composer, ConversationStatusViewModel status)
    {
        var picker = new ModelPicker();
        var footer = new StackPanel();
        footer.Children.Add(picker);
        footer.Children.Add(new Composer { Model = composer, Picker = picker });
        footer.Children.Add(new ConversationStatus { Model = status, Composer = composer, Picker = picker });
        return footer;
    }

    /// <summary>A sample conversation with a reply that reasoned and cited sources, and one whose reasoning is arriving.</summary>
    public static MessageListViewModel Reasoned()
    {
        List<ChatMessage> messages =
        [
            new("sample-reasoned-question", true, "A sample question that needs sources."),
            new("sample-reasoned-answer", false, "A sample answer drawn from two sample sources.")
            {
                Reasoning = "A sample line of reasoning.\n\nA second sample line that weighs the sources.",
                Sources =
                [
                    SourceLink.From("https://sample.example/first", "Sample source with a title")!,
                    SourceLink.From("https://www.sample.example/second", null)!,
                ],
            },
            new("sample-thinking-question", true, "A sample follow-up question."),
            new("sample-thinking-answer", false, string.Empty, Streaming: true) { Reasoning = "A sample line of reasoning, still arriving" },
        ];

        var list = new MessageListViewModel { BotName = "Sample lead bot", BotHue = BotIdentity.Hue(lead), Messages = messages, Thinking = true };
        list.Update();
        return list;
    }

    /// <summary>A sample conversation whose replies each name the model that wrote them.</summary>
    public static MessageListViewModel WrittenBy()
    {
        List<ChatMessage> messages =
        [
            new("sample-model-question", true, "A sample question for the bot's own model."),
            new("sample-model-answer", false, "A sample answer.") { RunId = sampleRun, EndsReply = true, Model = "sample-model" },
            new("sample-stronger-question", true, "A harder sample question."),
            new("sample-stronger-answer", false, "A sample answer from the stronger model.")
            {
                RunId = sampleStrongerRun,
                EndsReply = true,
                Model = "sample-stronger-model",
            },
        ];

        // A sample: the gallery reads no usage, so a reply says it used nothing.
        var list = new MessageListViewModel
        {
            BotName = "Sample lead bot",
            BotHue = BotIdentity.Hue(lead),
            Messages = messages,
            LoadUsage = runId => Task.FromResult(new RunUsageDetail(runId, "USD", new(null, 0, 0), null)),
        };
        list.Update();
        return list;
    }

    /// <summary>A sample conversation whose last message was edited once and whose reply was asked for three times.</summary>
    public static MessageListViewModel Versions()
    {
        List<ChatMessage> messages =
        [
            new(sampleEdited.ToString(), true, "A sample question, edited.") { Versions = new(2, 2, sampleQuestion, null), MayEdit = true, MayResend = true, MayDelete = true },
            new(sampleThirdReply.ToString(), false, "A sample answer, the third one asked for.")
            {
                RunId = sampleRun,
                EndsReply = true,
                Model = "sample-model",
                Versions = new(3, 3, sampleSecondReply, null),
                MayRegenerate = true,
                MayAnother = true,
                MayChangeText = true,
                MayDelete = true,
            },
        ];

        // A sample: the gallery sends nothing, so switching, editing, and asking again change nothing here.
        var list = new MessageListViewModel
        {
            BotName = "Sample lead bot",
            BotHue = BotIdentity.Hue(lead),
            Messages = messages,
            OnShowVersion = _ => Task.CompletedTask,
            OnRegenerate = _ => Task.CompletedTask,
            OnEdit = (_, _) => Task.CompletedTask,
            OnDelete = _ => Task.CompletedTask,
            OnFork = _ => Task.CompletedTask,
            OnChangeText = (_, _) => Task.CompletedTask,
        };
        list.Update();
        return list;
    }

    /// <summary>
    /// A sample conversation offering the bot's default, models on two sample connections with sample efforts, one
    /// starred, and a sample connection that needs a sign in.
    /// </summary>
    public static ComposerViewModel ChoosingModel()
    {
        var first = Guid.Parse("00000000-0000-7000-8000-0000000000a1");
        var second = Guid.Parse("00000000-0000-7000-8000-0000000000a2");
        string[] efforts = ["low", "medium", "high"];
        var composer = new ComposerViewModel { BotName = "Sample lead bot" };
        composer.ShowModels(new ConversationModelChoice(
            "sample-model",
            "Sample model",
            null,
            [
                new("sample-model", "Sample model", first, "Sample connection", efforts, WebSearch: true, Favorite: true),
                new("sample-fast-model", "Sample fast model", first, "Sample connection"),
                new("sample-stronger-model", "Sample stronger model", second, "Sample other connection", efforts),
            ],
            first,
            ReasoningEffort: "high")
        {
            Unavailable = [new(Guid.Parse("00000000-0000-7000-8000-0000000000a3"), "Sample sign in connection", "Sample kind", "Sign in to use it.", "sign-in")],
        });
        return composer;
    }

    #endregion

    #region Private Methods

    private static string Answer => """
        A sample answer with **bold words**, `inline code`, and a list:

        - a first sample point
        - a second sample point

        A closing sample sentence.
        """;

    private static Border Wide(FrameworkElement sample) => new() { Child = sample, Width = Tokens.Number("DvDialogWidth") };

    // As tall as a tall sample, and no wider than the page, so a phone shows the sample at its own width.
    private static Border Fitting(FrameworkElement sample) =>
        new() { Child = sample, MaxWidth = Tokens.Number("DvDialogWidth"), Height = Tokens.Number("DvDialogWidth") };

    private static Border Tall(FrameworkElement sample) =>
        new() { Child = sample, Width = Tokens.Number("DvDialogWidth"), Height = Tokens.Number("DvDialogWidth") };

    #endregion
}
