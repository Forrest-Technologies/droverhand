namespace Drover.Native.Pages;

/// <summary>
/// The gallery's samples of what a conversation shows and what opens beside one: tool calls in every phase, work
/// handed between bots, a bot asking for a person at its screen, files, and the panels. The handed work is the web
/// gallery's own sample. Every name, text, and value is a sample, and the gallery says so at its top.
/// </summary>
public static class ChatPieceSamples
{
    #region Private Fields

    private const string SampleBot = "Sample bot";

    private static readonly Guid sampleLead = Guid.Parse("00000000-0000-7000-8000-000000000001");

    private static readonly Guid sampleHelper = Guid.Parse("00000000-0000-7000-8000-000000000002");

    private static readonly DateTimeOffset sampleStart = new(2026, 1, 5, 8, 0, 0, TimeSpan.Zero);

    private static readonly string[] sampleLine = ["Sample lead bot", "Sample helper", "Sample scout", "Sample runner"];

    private static readonly ChatMessage[] handoffs =
    [
        Said("sample-handoff-1", "A sample reply that hands work over.",
            Handed("00000000-0000-7000-8000-000000000211", DelegationPhase.WaitingForYou, 0, work:
                Said("sample-handoff-2", "A sample line of the helper's work.",
                    Call("00000000-0000-7000-8000-000000000212", "awaiting_approval")))),
        Said("sample-handoff-3", "A sample reply with finished, failed, and refused work.",
            Handed("00000000-0000-7000-8000-000000000213", DelegationPhase.Done, 0, answer: "A sample answer with **bold** text."),
            Handed("00000000-0000-7000-8000-000000000214", DelegationPhase.Failed, 0),
            Handed("00000000-0000-7000-8000-000000000215", DelegationPhase.Refused, 0, refusal: DelegationRefusal.Loop)),
        Said("sample-handoff-4", "A sample reply with work handed down three levels.",
            Handed("00000000-0000-7000-8000-000000000216", DelegationPhase.Working, 0, work:
                Said("sample-handoff-5", "A sample line of the helper's work.",
                    Handed("00000000-0000-7000-8000-000000000217", DelegationPhase.Working, 1, work:
                        Said("sample-handoff-6", "A sample line one level further down.",
                            Handed("00000000-0000-7000-8000-000000000218", DelegationPhase.Working, 2)))))),
    ];

    #endregion

    #region Public Methods

    public static IEnumerable<GallerySection> Sections() =>
    [
        new(
            "Tool call",
            "Closed, a card reads what the bot did, its arguments on one line, and its state in words. Its edge is the theme's own color while the tool runs; a success seen as it happens turns it green for a moment, and a failure stays red. A call that waits is a question with two answers.",
            ToolCalls),
        new(
            "Work passing between bots",
            "A violet edge while the work is out, then the result's color. Inside: the other bot's own words and calls, and a call waiting for an answer. Past two levels a card links instead of nesting. Every name and text is a sample.",
            () => [Wide(Conversation(handoffs, sampleLine[0]))]),
        new(
            "A bot asks for a person at its screen",
            "Three moments, one card: the ask, the person holding the screen, and the answer given. Nothing moves while it waits.",
            Takeovers),
        new("Cards from a bot", "Sample cards bots can send in a conversation.", AgentCards),
        new(
            "A suggested rule",
            "A sample of the suggested rule card. Every name and sentence is a sample.",
            SuggestedRules),
        new(
            "A message the bot wrote on its own",
            "The message and its actions share one bubble. Every name and text is a sample.",
            OutreachRows),
        new("File", "A picture keeps its shape while it loads, a text file shows its first lines, and every file has the same way to get it.", Files),
        new("Files panel", "The files a person and a bot exchanged, newest first. The filter appears only when files came from both sides.", FilesPanels),
        new("Memory panel", "What a bot remembers about the person reading. Each note says where it came from and is changed in place.", MemoryPanels),
        new("Conversation search", "The box above the crew, empty, with sample results, with older messages not yet searched, searching, finding nothing, and failing. A result opens its conversation at the message.", () => PanelSamples.Searches()),
        new("Summary panel", "The summary the server keeps of a conversation, and what it says when there is none.", () => PanelSamples.Summaries()),
        new("Screen panel", "The panel around a bot's screen: every state with no screen to show, and the sandbox's state above one that is. Here a labeled box stands where the screen is drawn.", () => PanelSamples.Screens()),
        new("Sandbox screen", "A bot's sandbox screen, driven and then only looked at. The picture is a sample surface.", () => PanelSamples.SandboxScreens()),
        new("Activity panel", "A run as a timeline, read from its stream. This sample run waits for a person, so nothing in it moves.", () => PanelSamples.Activities()),
    ];

    #endregion

    #region Agent Cards

    private static IEnumerable<UIElement> AgentCards()
    {
        var picker = new ChoicesSpec(["Sales", "Returns", "Stock"], false)
        {
            Title = "Which sample report should I start with?",
            Fallback = "Sample report options",
        };
        var replies = new RepliesSpec(["Continue", "Pause"])
        {
            Title = "Sample quick replies",
            Fallback = "Continue or Pause",
        };
        var callId = Guid.Parse("00000000-0000-7000-8000-000000000315");
        var answer = new CardAnswer(callId, Choices: [1]);
        var chosen = CardStates.ChosenWords(picker, answer);
        var failed = new CardStatus(CardState.Failed, CardStates.Failed("The connection was interrupted."));
        var form = new FormSpec(
            [
                new("day", "Day", "date", true, null, null, null),
                new("people", "People", "number", true, 2, 8, null),
                new("room", "Room", "choice", false, null, null, ["Small room", "Large room"]),
            ])
        {
            Title = "Book the sample meeting room",
            Fallback = "Day, People and Room",
        };
        var longForm = form with
        {
            Title = "A sample form with 20 fields",
            Fields = [.. Enumerable.Range(1, 20).Select(index => new CardField($"field{index}", $"Field {index}", "text", false, null, null, null))],
        };
        var formAnswer = new CardAnswer(callId, Values: new Dictionary<string, string>
        {
            ["day"] = "2026-12-12",
            ["people"] = "6",
            ["room"] = "Large room",
        });
        var checklist = new ChecklistSpec(
            [
                new("Copy the files", "done"),
                new("Check the totals", "doing"),
                new("Send the summary", "to_do"),
                new("Fetch the receipts", "failed"),
            ])
        {
            Title = "Moving the sample reports",
            Fallback = "Copy the files, check the totals, and send the summary.",
        };
        var table = new TableSpec(["Orders", "Product", "Period", "Region"], [["12", "Blue mug", "Today", "North"], ["3", "Red bowl", "Yesterday", "South"]])
        {
            Title = "Sample order totals",
            Fallback = "Blue mug: 12. Red bowl: 3.",
        };
        var board = new BoardSpec(
            [new("1,240", "Orders", null), new("USD 18,300", "Takings", null), new("37", "Returns", null), new("4", "Late parcels", "attention")],
            [new("Payments", "ok"), new("Shipping", "attention")],
            [new("Top product", "Blue mug", "https://shop.example/"), new("Slowest day", "Tuesday", null)])
        {
            Title = "How the sample shop did",
            Fallback = "1,240 orders, USD 18,300 in takings, 37 returns, and 4 late parcels.",
        };
        var newer = new CardSpec
        {
            Title = "A sample card from a newer version",
            Fallback = "Read this plain text fallback.",
        };
        return
        [
            Wide(SampleCard(replies, new(CardState.Waiting, CardStates.Waiting), callId)),
            Wide(SampleCard(replies, new(CardState.Sending, CardStates.Sending), callId)),
            Wide(SampleCard(replies, failed, callId)),
            Wide(SampleCard(picker, new(CardState.Waiting, CardStates.Waiting), callId)),
            Wide(SampleCard(picker, new(CardState.Sending, CardStates.Sending), callId)),
            Wide(SampleCard(picker, new(CardState.Answered, chosen, answer), callId)),
            Wide(SampleCard(picker, new(CardState.AnsweredElsewhere, chosen, answer), callId)),
            Wide(SampleCard(picker, new(CardState.AnsweredBySomeoneElse, CardStates.ChosenWords(picker, answer, "Sam"), answer), callId)),
            Wide(SampleCard(picker, new(CardState.Closed, CardStates.Closed), callId)),
            Wide(SampleCard(picker, failed, callId)),
            Wide(SampleCard(picker, new(CardState.ReadOnly, "Only Sam can answer this."), callId)),
            Wide(SampleCard(form, new(CardState.Waiting, CardStates.Waiting), callId)),
            Wide(SampleCard(form, new(CardState.Sending, CardStates.Sending), callId)),
            Wide(SampleCard(form, new(CardState.Answered, CardStates.ChosenWords(form, formAnswer), formAnswer), callId)),
            Wide(SampleCard(form, new(CardState.AnsweredElsewhere, CardStates.ChosenWords(form, formAnswer), formAnswer), callId)),
            Wide(SampleCard(form, new(CardState.AnsweredBySomeoneElse, CardStates.ChosenWords(form, formAnswer, "Sam"), formAnswer), callId)),
            Wide(SampleCard(form, new(CardState.Closed, CardStates.Closed), callId)),
            Wide(SampleCard(form, failed, callId)),
            Wide(SampleCard(form, new(CardState.ReadOnly, "Only Sam can answer this."), callId)),
            Wide(SampleCard(longForm, new(CardState.Waiting, CardStates.Waiting), callId)),
            Wide(SampleCard(checklist, new(CardState.Waiting), callId)),
            Wide(SampleCard(table, new(CardState.Waiting), callId)),
            Wide(SampleCard(board, new(CardState.Waiting), callId)),
            Wide(SampleCard(newer, new(CardState.NotShown, CardStates.NotShown), callId)),
            Wide(SampleCard(checklist with
            {
                Title = "A sample checklist with 200 items",
                Items = [.. Enumerable.Range(1, 200).Select(index => new CardItem($"Item {index}", "to_do"))],
            }, new(CardState.Waiting), callId)),
            Wide(SampleCard(table with
            {
                Title = "A sample table with 1,000 rows",
                Rows = [.. Enumerable.Range(1, 1000).Select(index => new[] { index.ToString(System.Globalization.CultureInfo.InvariantCulture), "Blue mug", "Today", "North" })],
            }, new(CardState.Waiting), callId)),
        ];
    }

    private static CardCall SampleCard(CardSpec spec, CardStatus status, Guid callId)
    {
        var tool = new ToolCallView(callId, "conversation_show", "Show a card", "{}", "allow", "completed").ToCard() with
        {
            Card = spec,
            CardStatus = status,
        };
        var card = new CardCall(tool) { Send = _ => Task.FromResult<string?>("This sample does not send a message.") };
        card.Show(tool, SampleBot);
        return card;
    }

    #endregion

    #region Tool Calls

    private static IEnumerable<UIElement> ToolCalls()
    {
        var command = """{"command":"sample --command"}""";
        var printed = View("00000000-0000-7000-8000-000000000301", "sandbox.run", command, "completed") with
        {
            Preview = """{"exit_code":0,"stdout":"sample output\nsecond sample line"}""",
        };
        var failed = View("00000000-0000-7000-8000-000000000302", "sandbox.run", command, "failed") with
        {
            Preview = """{"error":"A sample reason the command could not run."}""",
        };
        var nonzero = View("00000000-0000-7000-8000-000000000303", "sandbox.run", command, "completed") with
        {
            Preview = """{"exit_code":7,"stdout":"sample output","stderr":"sample error output"}""",
            Pieces = [new("stdout", "sample output\n"), new("stderr", "sample error output\n")],
        };
        var writes = View("00000000-0000-7000-8000-000000000306", "sandbox.write_file", """{"path":"/sample/notes.md","content":"A sample line."}""", "awaiting_approval");
        var makes = View(
            "00000000-0000-7000-8000-000000000307",
            "crew.add",
            """{"name":"Sample scout","description":"A sample purpose.","instructions":"A sample instruction.\nA second sample line."}""",
            "awaiting_approval") with
        {
            Details = [new(ToolApprovalRequested.ModelDetail, "sample-model"), new(ToolApprovalRequested.BeneathDetail, sampleLine[0])],
        };
        var noteId = Guid.Parse("00000000-0000-7000-8000-000000000309");
        var remembered = View("00000000-0000-7000-8000-000000000308", "memory.save", """{"text":"A sample note."}""", "completed") with
        {
            Preview = $$$"""{"note":{"id":"{{{noteId}}}","text":"A sample note."}}""",
        };

        var note = Card(remembered.ToCard());
        note.MemoryHref = PanelSamples.Here;
        note.Forget = (_, _) =>
        {
            note.Forgotten = true;
            return Task.FromResult(new ForgetOutcome(true));
        };

        return
        [
            Wide(Card(View("00000000-0000-7000-8000-000000000300", "sandbox.run", command, "running").ToCard())),
            Wide(Card(printed.ToCard())),
            Wide(Card(failed.ToCard())),
            Wide(Opened(Card(nonzero.ToCard()))),
            Wide(Card(View("00000000-0000-7000-8000-000000000304", "sandbox.run", command, "interrupted").ToCard())),
            Wide(Card(View("00000000-0000-7000-8000-000000000305", "sandbox.run", command, "denied").ToCard())),
            Wide(Card(writes.ToCard())),
            Wide(Card(makes.ToCard())),
            Wide(note),
        ];
    }

    private static ToolCallCard Card(ToolCard card, string botName = SampleBot) =>
        new() { Card = card, BotName = botName, Decide = (_, _) => Task.FromResult<string?>(null) };

    private static ToolCallView View(string id, string tool, string arguments, string state) =>
        new(Guid.Parse(id), tool, tool, arguments, "write", state, IsError: state is "failed");

    #endregion

    #region Handed Work

    // A stand-in for the conversation's own entry: a bot's words, then the cards of the calls it made with them.
    private static StackPanel Conversation(IEnumerable<ChatMessage> messages, string botName)
    {
        var column = new StackPanel { Spacing = Tokens.Number("DvSpace2") };
        foreach (var message in messages)
        {
            column.Children.Add(new MarkdownView { Text = message.Text });
            foreach (var tool in message.Tools)
            {
                column.Children.Add(tool.Delegation is { } work
                    ? new DelegationCard { Item = work, ChildContent = work.Work.Count > 0 ? Conversation(work.Work, work.ChildName) : null }
                    : Card(tool, botName));
            }
        }

        return column;
    }

    private static ChatMessage Said(string key, string text, params ToolCard[] tools) => new(key, false, text) { Tools = tools };

    private static ToolCard Call(string id, string state) =>
        new ToolCallView(Guid.Parse(id), "sandbox_run", "sandbox_run", """{"command":"sample command"}""", "write", state).ToCard();

    // A sample card for handed work: each level down is handed to the next sample bot in the line.
    private static ToolCard Handed(
        string id,
        DelegationPhase phase,
        int depth,
        ChatMessage? work = null,
        string? answer = null,
        DelegationRefusal refusal = DelegationRefusal.None) =>
        Call(id, "running") with
        {
            Delegation = new DelegationItem(
                Guid.Parse(id), sampleLine[depth], depth == 0 ? sampleHelper : Guid.Parse(id), sampleLine[depth + 1],
                "Sample task: find three sample sources.\nA second sample line.", phase, answer, refusal, PanelSamples.Here, depth)
            {
                Work = work is null ? [] : [work],
            },
        };

    #endregion

    #region Takeovers

    private static IEnumerable<UIElement> Takeovers()
    {
        var reason = "A sample reason: sign in to the sample site.";
        var call = new Takeover(Guid.Parse("00000000-0000-7000-8000-000000000401"), reason, TakeoverPhase.Asked);
        var takeovers = new ScreenTakeovers(null, ScreenAccess.NotPermitted, null, _ => Task.FromResult<string?>(null), (_, _, _) => Task.FromResult<string?>(null));

        return
        [
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Asked }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Asked, Access = ScreenAccess.Unknown }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Asked, Access = ScreenAccess.Missing, SetupHref = PanelSamples.Here }),
            Wide(new TakeoverCard { BotName = sampleLine[1], Reason = reason, Phase = TakeoverPhase.Asked, Access = ScreenAccess.Elsewhere, SetupHref = PanelSamples.Here }),
            Wide(new TakeoverCall { Takeover = call, BotName = SampleBot, Takeovers = takeovers }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Holding }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Holding, AnswerBesideScreen = true }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Holding, Sending = true, Problem = "A sample problem: your answer was not sent." }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.Done }),
            Wide(new TakeoverCard { BotName = SampleBot, Reason = reason, Phase = TakeoverPhase.CouldNot }),
        ];
    }

    #endregion

    #region Files

    private static IEnumerable<UIElement> Files() =>
    [
        Wide(PanelSamples.Picture()),
        Wide(new FileCard
        {
            File = Text("00000000-0000-7000-8000-000000000502", fromBot: true),
            ReadWhole = _ => Task.FromResult(new FileText("A sample first line.\nA sample second line.\nA sample third line, shown on Show all.", Cut: false)),
        }),
        Wide(new FileCard { File = Report("00000000-0000-7000-8000-000000000503", fromBot: true) with { Caption = "A sample caption." } }),
    ];

    private static IEnumerable<UIElement> FilesPanels()
    {
        SharedFile[] both = [Report("00000000-0000-7000-8000-000000000511", fromBot: true), Text("00000000-0000-7000-8000-000000000512", fromBot: false)];
        var failed = new FilesPanel { State = FilesPanelState.Failed, BotName = SampleBot, Problem = "A sample problem: the server did not answer." };
        failed.Retry += (_, _) => failed.State = FilesPanelState.Loading;

        return
        [
            Wide(new FilesPanel { State = FilesPanelState.Loading, BotName = SampleBot }),
            Wide(failed),
            Wide(new FilesPanel { State = FilesPanelState.Ready, BotName = SampleBot }),
            Wide(new FilesPanel { State = FilesPanelState.Ready, BotName = SampleBot, Files = both }),
        ];
    }

    private static SharedFile Text(string id, bool fromBot) =>
        new(Guid.Parse(id), "sample-notes.txt", "text/plain", 5_000, PanelSamples.Here, fromBot, sampleStart, PanelSamples.Here, Preview: "A sample first line.\nA sample second line.");

    private static SharedFile Report(string id, bool fromBot) =>
        new(Guid.Parse(id), "sample-report.pdf", "application/pdf", 3_400_000, PanelSamples.Here, fromBot, sampleStart.AddDays(-1), PanelSamples.Here);

    #endregion

    #region Memory

    private static IEnumerable<UIElement> MemoryPanels()
    {
        MemoryNote[] notes =
        [
            new(Guid.Parse("00000000-0000-7000-8000-000000000601"), "A sample note the bot wrote.", true, sampleStart, PanelSamples.Here),
            new(Guid.Parse("00000000-0000-7000-8000-000000000602"), "A sample note the person wrote.", false, sampleStart.AddDays(-1), null),
        ];
        var failed = new MemoryPanel { State = MemoryPanelState.Failed, BotName = SampleBot, Problem = "A sample problem: the server did not answer." };
        failed.Retry += (_, _) => failed.State = MemoryPanelState.Loading;
        var ready = new MemoryPanel { State = MemoryPanelState.Ready, BotName = SampleBot, Notes = notes, NearlyFull = true };
        ready.OnAdd = _ => Task.FromResult<string?>("A sample problem: the note was not saved.");
        ready.OnChange = (_, _) => Task.FromResult<string?>(null);
        ready.Remove += (_, id) => ready.Notes = [.. ready.Notes.Where(note => note.Id != id)];

        return
        [
            Wide(new MemoryPanel { State = MemoryPanelState.Loading, BotName = SampleBot }),
            Wide(failed),
            Wide(new MemoryPanel { State = MemoryPanelState.Off, BotName = SampleBot, Notes = notes[..1], EditorHref = PanelSamples.Here }),
            Wide(new MemoryPanel { State = MemoryPanelState.Ready, BotName = SampleBot }),
            Wide(ready),
        ];
    }

    #endregion

    #region A Suggested Rule

    private static IEnumerable<UIElement> SuggestedRules()
    {
        const string Sentence = "Always ask me before sending a sample email.";
        const string WhatItDoes = "Before a tool that changes something. Asks you.";
        return
        [
            Wide(SampleCard(RuleSuggestionPhase.Waiting, Sentence, WhatItDoes)),
            Wide(SampleCard(RuleSuggestionPhase.Waiting, Sentence, WhatItDoes, forAllBots: true)),
            Wide(SampleCard(RuleSuggestionPhase.Adding, Sentence, WhatItDoes)),
            Wide(SampleCard(
                RuleSuggestionPhase.CouldNotAdd, Sentence, WhatItDoes, problem: "The rule could not be saved.")),
            Wide(SampleCard(RuleSuggestionPhase.Added, Sentence, WhatItDoes)),
            Wide(Opened(SampleCard(RuleSuggestionPhase.Added, Sentence, WhatItDoes))),
            Wide(Opened(SampleCard(RuleSuggestionPhase.Added, Sentence, WhatItDoes, forAllBots: true))),
            Wide(SampleCard(RuleSuggestionPhase.NotAdded, Sentence, WhatItDoes)),
            Wide(Opened(SampleCard(RuleSuggestionPhase.NotAdded, Sentence, WhatItDoes))),
            Wide(Opened(SampleCard(
                RuleSuggestionPhase.Closed,
                Sentence,
                WhatItDoes,
                why: RuleSuggestionCardViewModel.BotRemovedSentence))),
            Wide(Opened(SampleCard(RuleSuggestionPhase.NotAdded, Sentence, WhatItDoes, suggestionsOff: true))),
        ];
    }

    private static RuleSuggestionCard SampleCard(
        RuleSuggestionPhase phase,
        string sentence,
        string whatItDoes,
        string? problem = null,
        string? why = null,
        bool suggestionsOff = false,
        bool forAllBots = false)
    {
        var card = new RuleSuggestionCard();
        card.Show(
            RuleSuggestionCardViewModel.Sample(phase, SampleBot, sentence, whatItDoes, problem, why, suggestionsOff, forAllBots),
            open: false);
        return card;
    }

    #endregion

    #region A Message The Bot Wrote On Its Own

    private static IEnumerable<UIElement> OutreachRows()
    {
        var draft = Guid.Parse("00000000-0000-7000-8000-000000000701");
        return
        [
            SampleOutreach("A sample heads up: the sample review starts in ten minutes.", OutreachPhase.Open, "heads_up"),
            SampleOutreach(
                "A sample note: the sample report was useful.", OutreachPhase.Open, "prep", OutreachCardViewModel.UsefulAnswer),
            SampleOutreach(
                "A sample open loop: the sample reply to the sample supplier is still waiting.",
                OutreachPhase.Open,
                OutreachCardViewModel.OpenLoopKind),
            SampleOutreach(
                "A sample draft is ready for the sample supplier. Nothing is sent until you approve it.",
                OutreachPhase.Open,
                OutreachCardViewModel.DraftReadyKind,
                draftThreadId: draft),
            SampleOutreach(
                "A sample open loop, put down.", OutreachPhase.PutDown, OutreachCardViewModel.OpenLoopKind),
            SampleOutreach(
                "A sample open loop, muted.", OutreachPhase.Muted, OutreachCardViewModel.OpenLoopKind),
            SampleOutreach(
                "A sample answer that was not saved.",
                OutreachPhase.CouldNotSave,
                "heads_up",
                problem: "The answer could not be saved."),
        ];
    }

    private static ChatEntry SampleOutreach(
        string words,
        OutreachPhase phase,
        string kind,
        string? feedback = null,
        Guid? draftThreadId = null,
        string? problem = null)
    {
        var sample = new ChatEntry();
        sample.Show(
            Said($"sample-outreach-{kind}-{phase}", words) with
            {
                Outreach = OutreachCardViewModel.Sample(phase, kind, feedback, sampleLead, draftThreadId, problem),
            },
            new(SampleBot, BotIdentity.Hue(sampleLead)) { BotId = sampleLead });
        return Wide(sample);
    }

    #endregion

    #region Private Methods

    private static T Wide<T>(T element)
        where T : UIElement
    {
        FlowPanel.SetFullRow(element, true);
        return element;
    }

    // Opens a card once it is on the page, as a person pressing it would, so the gallery shows what an open one holds.
    private static T Opened<T>(T card)
        where T : FrameworkElement
    {
        card.Loaded += (_, _) => card.DispatcherQueue.TryEnqueue(() =>
        {
            if (Find<Disclosure>(card) is { } section)
            {
                section.Open = true;
            }
        });
        return card;
    }

    private static T? Find<T>(DependencyObject root)
        where T : class
    {
        for (var index = 0; index < VisualTreeHelper.GetChildrenCount(root); index++)
        {
            var child = VisualTreeHelper.GetChild(root, index);
            if ((child as T ?? Find<T>(child)) is { } found)
            {
                return found;
            }
        }

        return null;
    }

    #endregion
}
