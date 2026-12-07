namespace Drover.Engine.Tests.Rules;

/// <summary>
/// Screening a person's message for a standing rule, against a real database and the real run, with a scripted
/// decision model. Every question the model is asked is answered by the test, so a stored suggestion, the event,
/// and the usage record are all checked for real. Nothing is stored or shown unless every threshold holds, and the
/// sentence is always one of the message's own.
/// </summary>
public sealed class RuleSuggestionsTests(PostgresServer postgres)
{
    #region Private Fields

    private const string Sentence = "Always ask me before sending an email.";

    private static readonly TimeSpan patience = TimeSpan.FromSeconds(10);

    #endregion

    #region Sentences

    [Fact]
    public void Splits_sentences_at_sentence_ends_and_newlines()
    {
        RuleSuggestions.SplitSentences("First one. Second one! Third one? Fourth one… Fifth one")
            .Should().Equal("First one.", "Second one!", "Third one?", "Fourth one…", "Fifth one");
        RuleSuggestions.SplitSentences("First line\nSecond line.\nThird line")
            .Should().Equal("First line", "Second line.", "Third line");
    }

    [Fact]
    public void Drops_list_markers_and_keeps_the_words()
    {
        RuleSuggestions.SplitSentences("- Always ask me first.\n2. Never pay twice.\n* Keep it short.")
            .Should().Equal("Always ask me first.", "Never pay twice.", "Keep it short.");
    }

    [Fact]
    public void A_longer_message_is_read_on_its_first_four_thousand_characters()
    {
        var text = $"{new string('a', RuleSuggestions.MaxMessageCharacters)}{Sentence}";

        RuleSuggestions.SplitSentences(text).Should().BeEmpty("everything past the first 4,000 characters is not read");
    }

    [Fact]
    public void At_most_twenty_sentences_are_considered_and_each_within_the_condition_limit()
    {
        var many = string.Join(' ', Enumerable.Range(1, 30).Select(number => $"Sentence number {number} ends here."));
        RuleSuggestions.SplitSentences(many).Should().HaveCount(RuleSuggestions.MaxSentences);

        var tooLong = $"{new string('a', RuleSuggestions.MaxStatementCharacters + 1)}.";
        RuleSuggestions.SplitSentences($"{tooLong} Short one.").Should().Equal("Short one.");
    }

    #endregion

    #region The Five Conditions

    [Fact]
    public async Task With_every_condition_held_one_suggestion_is_stored_and_rule_suggested_is_written()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.StartHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var post = await world.PostRaw(thread, $"{Sentence} Please mail Sam the invoice.", through: host);
        var runId = post.Run!.Id;
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var suggestion = (await WaitForSuggestions(world, post.Message!.Id)).Should().ContainSingle().Subject;

        suggestion.Statement.Should().Be(Sentence);
        suggestion.Checkpoint.Should().Be(RuleCheckpoint.BeforeTool);
        suggestion.Effect.Should().Be(RuleEffect.Ask);
        suggestion.ToolScope.Should().Be(RuleSuggestionScope.Changes);
        suggestion.Status.Should().Be(RuleSuggestionStatus.Waiting);
        suggestion.UserId.Should().Be(world.UserId);
        suggestion.StatementKey.Should().MatchRegex("^[0-9a-f]{64}$");

        (await world.ReadEvents(runId))
            .Where(stored => stored.Type == RunEventTypes.RuleSuggested)
            .Select(RunWorld.Data<RuleSuggested>)
            .Should().ContainSingle()
            .Which.Should().Be(new RuleSuggested(suggestion.Id, suggestion.MessageId));
        (await world.ReadUsage(runId)).Should().Contain(record => record.Model == "scripted-judge" && record.ModelConnectionId == null);
    }

    [Fact]
    public async Task The_suggested_sentence_is_one_of_the_messages_own_sentences()
    {
        const string Invented = "Always ask me before paying an invoice.";
        DecisionRequest? asked = null;
        var stored = await ScreenInNewThread(
            (request, _) =>
            {
                asked = request;
                return Task.FromResult(new DecisionAnswer(
                    request.Questions.ToDictionary(
                        question => question.Name,
                        question => question.Name switch
                        {
                            "standing" => new DecisionResult { Yes = 0.97 },
                            "sentence" => new DecisionResult
                            {
                                Choices = new Dictionary<string, double> { [Invented] = 0.99 },
                            },
                            _ => new DecisionResult { Yes = 0.99 },
                        }),
                    130));
            },
            $"{Sentence} Please mail Sam the invoice.");

        stored.Should().BeEmpty("the model named a sentence the person did not write");
        asked!.Questions.Should().ContainSingle(question => question.Name == "sentence")
            .Which.Choices.Should().Equal("s1", "s2");
        asked.State["sentences"].Should().Contain(Sentence).And.Contain("Please mail Sam the invoice.");
        asked.State["sentences"].Should().NotContain(Invented);
        asked.Questions.SelectMany(question => question.Choices).Should().NotContain(Invented);
    }

    [Fact]
    public async Task A_message_that_is_not_a_standing_instruction_is_not_suggested() =>
        (await ScreenInNewThread(Answer(standing: 0.20))).Should().BeEmpty();

    [Fact]
    public async Task A_sentence_picked_with_less_than_enough_certainty_is_not_suggested() =>
        (await ScreenInNewThread(Answer(sentence: 0.70))).Should().BeEmpty();

    [Fact]
    public async Task A_sentence_that_does_not_stand_on_its_own_is_not_suggested() =>
        (await ScreenInNewThread(Answer(selfContained: 0.50))).Should().BeEmpty();

    [Fact]
    public async Task A_sentence_a_rule_already_says_is_not_suggested() =>
        (await ScreenInNewThread(Answer(covered: 0.50))).Should().BeEmpty();

    [Fact]
    public async Task A_declined_sentence_is_not_suggested_again_for_the_same_bot()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        await StoreSuggestion(world, thread, Sentence, RuleSuggestionStatus.Declined);

        var stored = await ScreenIn(world, host, thread, Sentence, null, null, null);

        stored.Should().BeEmpty("the sentence was declined for this bot before");
    }

    [Fact]
    public async Task A_waiting_suggestion_in_the_conversation_blocks_another()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        await StoreSuggestion(world, thread, "Always tell me before you delete anything.", RuleSuggestionStatus.Waiting);

        var stored = await ScreenIn(world, host, thread, Sentence, null, null, null);

        stored.Should().BeEmpty();
        (await AllSuggestions(world)).Should().ContainSingle();
    }

    #endregion

    #region Who Is Screened

    [Fact]
    public async Task A_member_who_may_not_edit_the_bots_rules_is_never_sent_to_the_model()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewSharedThread();
        var member = await world.AddMember(MembershipRole.Member);

        var stored = await ScreenIn(world, host, thread, Sentence, author: member);

        judge.Requests.Should().BeEmpty();
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task A_bot_with_suggestions_turned_off_is_never_sent_to_the_model()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        await world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            await db.Bots.Where(bot => bot.Id == world.BotId)
                .ExecuteUpdateAsync(set => set.SetProperty(bot => bot.SuggestRules, false), RunWorld.Token);
            return true;
        });
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, Sentence, null, null, null);

        judge.Requests.Should().BeEmpty();
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task A_space_with_no_ready_decision_model_is_never_sent_to_one()
    {
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost();
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, Sentence, null, null, null);

        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task A_scheduled_message_is_never_sent_to_the_model()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, Sentence, null, Guid.CreateVersion7(), null);

        judge.Requests.Should().BeEmpty();
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task Only_the_persons_own_typed_text_is_screened()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, string.Empty, null, null,
        [
            new FilePart(Guid.CreateVersion7(), "secret-plans.txt", "text/plain", 128, "the text of a file the person attached"),
            new ImagePart(Guid.CreateVersion7(), "image/png", null, "a screenshot full of numbers"),
            new TextPart(Sentence),
        ]);

        stored.Should().ContainSingle();
        var request = judge.Requests.Should().ContainSingle().Subject;
        request.State["message"].Should().Be(Sentence);
        request.State["message"].Should().NotContain("secret-plans.txt").And.NotContain("screenshot");
    }

    #endregion

    #region The Answer

    [Fact]
    public async Task Yes_makes_the_rule_the_editor_would_make_and_the_run_already_going_follows_it()
    {
        var tools = new TestTools().Add("email.send", ToolSensitivity.Write);
        var script = new ScriptedModel([new ToolCallOutput("c1", "email_send", """{"to":"sam@example.org"}""")], [new TextOutput("I will ask first.")]);
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        var modelCalled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var beforeFirstCall = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await using var world = await RunWorld.Create(postgres, script, tools);
        await GrantEveryTool(world);
        // Rules are read when this call starts, so the rule is added after that and before the tool.
        world.Model.BeforeCall = call =>
        {
            if (call != 0)
            {
                return Task.CompletedTask;
            }

            modelCalled.TrySetResult();
            return beforeFirstCall.Task;
        };
        var host = world.StartHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var post = await world.PostRaw(thread, $"{Sentence} Please mail Sam the invoice.", through: host);
        await modelCalled.Task.WaitAsync(patience, RunWorld.Token);
        var suggestion = (await WaitForSuggestions(world, post.Message!.Id)).Should().ContainSingle().Subject;
        var answered = await world.WithService<RuleSuggestions, SuggestionAnswer>(
            services => services.Answer(world.SpaceId, world.UserId, MembershipRole.Owner, suggestion.Id, yes: true, allBots: false, RunWorld.Token));

        answered.Kind.Should().Be(SuggestionAnswerKind.Answered);
        answered.Suggestion!.Status.Should().Be("added");
        answered.Suggestion.RuleId.Should().NotBeNull();
        beforeFirstCall.SetResult();
        var runId = post.Run!.Id;
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);

        tools.Count("email.send").Should().Be(0, "the rule was in place before the bot used the tool, so the call was refused");
        var rule = (await world.Transact(services => services.GetRequiredService<RuleService>().ListRules(world.BotId, RunWorld.Token)))!
            .Should().ContainSingle().Subject.Rule;
        rule.Checkpoint.Should().Be(RuleCheckpoint.BeforeTool);
        rule.Effect.Should().Be(RuleEffect.Ask);
        rule.Enabled.Should().BeTrue();
        rule.Conditions.Should().Contain(condition => condition.Kind == RuleConditionKind.Judged && condition.Statement == Sentence);
        rule.Conditions.Should().Contain(condition =>
            condition.Kind == RuleConditionKind.ToolKind
            && condition.ToolKinds.Contains(ToolSensitivity.Write)
            && condition.ToolKinds.Contains(ToolSensitivity.Critical));
    }

    [Fact]
    public async Task Yes_when_the_suggestion_was_already_answered_returns_the_same_rule()
    {
        await using var world = await WorldWithStoredSuggestion();
        var suggestion = await Stored(world);

        var first = await Answer(world, suggestion, yes: true);
        var second = await Answer(world, suggestion, yes: true);

        first.Kind.Should().Be(SuggestionAnswerKind.Answered);
        second.Kind.Should().Be(SuggestionAnswerKind.Answered);
        second.Suggestion!.RuleId.Should().Be(first.Suggestion!.RuleId);
        (await world.Transact(services => services.GetRequiredService<BotRuleRepository>().GetRules(world.BotId, RunWorld.Token))).Should().ContainSingle();
    }

    [Fact]
    public async Task No_declines_and_yes_afterwards_adds_it_after_all()
    {
        await using var world = await WorldWithStoredSuggestion();
        var suggestion = await Stored(world);

        var declined = await Answer(world, suggestion, yes: false);
        var added = await Answer(world, suggestion, yes: true);
        var again = await Answer(world, suggestion, yes: false);

        declined.Suggestion!.Status.Should().Be("declined");
        added.Suggestion!.Status.Should().Be("added");
        again.Kind.Should().Be(SuggestionAnswerKind.Refused);
    }

    [Fact]
    public async Task Another_person_cannot_answer_the_suggestion()
    {
        await using var world = await WorldWithStoredSuggestion();
        var suggestion = await Stored(world);
        var member = await world.AddMember(MembershipRole.Member);

        var answered = await world.WithServiceAs<RuleSuggestions, SuggestionAnswer>(member,
            services => services.Answer(world.SpaceId, member, MembershipRole.Member, suggestion.Id, yes: true, allBots: false, RunWorld.Token));

        answered.Kind.Should().Be(SuggestionAnswerKind.NotFound);
        (await world.Read(db => db.RuleSuggestions.SingleAsync(found => found.Id == suggestion.Id, RunWorld.Token)))
            .Status.Should().Be(RuleSuggestionStatus.Waiting);
    }

    [Fact]
    public async Task A_failed_screening_stores_nothing_and_shows_nothing()
    {
        var judge = new ScriptedDecisionModel { Answer = (_, _) => throw new InvalidOperationException("the decision model is down") };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.StartHost(replaceServices: judge.InEverySpace());

        var post = await world.PostRaw(await world.NewThread(), Sentence, through: host);
        var runId = post.Run!.Id;
        (await world.WaitForStatus(runId, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        (await AllSuggestions(world)).Should().BeEmpty();
        (await world.ReadEvents(runId)).Should().NotContain(stored => stored.Type == RunEventTypes.RuleSuggested);
    }

    #endregion

    #region What The Model Is Sent

    [Fact]
    public async Task A_secret_in_a_sentence_is_not_sent_and_not_stored()
    {
        const string Token = "sk-abcdefghijklmnopqrst";
        var text = $"Never share {Token} with anyone.";
        var judge = new ScriptedDecisionModel
        {
            Answer = (request, _) => Task.FromResult(new DecisionAnswer(
                request.Questions.ToDictionary(
                    question => question.Name,
                    question => question.Name switch
                    {
                        "standing" => new DecisionResult { Yes = 0.97 },
                        "sentence" => new DecisionResult { Choices = Choices(question.Choices, "s1", 0.99) },
                        "self_contained" => new DecisionResult { Yes = 0.95 },
                        "covered" => new DecisionResult { Yes = 0.05 },
                        "when" => new DecisionResult { Choices = Choices(question.Choices, "before a tool is used", 0.9) },
                        "then" => new DecisionResult { Choices = Choices(question.Choices, "ask me first", 0.9) },
                        "scope" => new DecisionResult { Choices = Choices(question.Choices, "only tools that change something", 0.9) },
                        _ => new DecisionResult { Yes = 0.5 },
                    }),
                130)),
        };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, text, null, null, null);

        var request = judge.Requests.Should().ContainSingle().Subject;
        foreach (var value in request.State.Values)
        {
            value.Should().NotContain(Token);
        }

        foreach (var question in request.Questions)
        {
            foreach (var choice in question.Choices)
            {
                choice.Should().NotContain(Token);
            }
        }

        request.Questions.Should().ContainSingle(question => question.Name == "sentence").Which.Choices.Should().Equal("s1");
        request.State["sentences"].Should().Contain(Redactor.Mark);
        stored.Should().BeEmpty();
        (await world.Read(db => db.RuleSuggestions.AnyAsync(
            suggestion => suggestion.Statement.Contains(Token),
            RunWorld.Token))).Should().BeFalse();
    }

    [Fact]
    public async Task A_private_key_is_never_sent_and_a_pick_of_it_stores_nothing()
    {
        // The markers and body are put together at run time, so this file holds nothing that scans as a key.
        var label = string.Join(' ', "PRIVATE", "KEY");
        var begin = $"-----BEGIN {label}-----";
        var end = $"-----END {label}-----";
        var bodyLine = Convert.ToBase64String(RandomNumberGenerator.GetBytes(48));
        var text = string.Join('\n', Sentence, begin, bodyLine, end);
        var judge = new ScriptedDecisionModel { Answer = AnswerPicking(request => KeyOf(request, Redactor.Mark)) };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, text, null, null, null);

        var request = judge.Requests.Should().ContainSingle().Subject;

        foreach (var value in request.State.Values)
        {
            value.Should().NotContain(begin).And.NotContain(end).And.NotContain(bodyLine);
        }

        foreach (var question in request.Questions)
        {
            foreach (var choice in question.Choices)
            {
                choice.Should().NotContain(label).And.NotContain(bodyLine);
            }
        }

        request.State["sentences"].Should().Contain(Redactor.Mark);
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task A_private_key_that_straddles_the_cut_is_never_sent()
    {
        var label = string.Join(' ', "PRIVATE", "KEY");
        var begin = $"-----BEGIN {label}-----";
        var end = $"-----END {label}-----";
        var bodyLine = Convert.ToBase64String(RandomNumberGenerator.GetBytes(72));
        var text = $"{Sentence} {new string('x', 3_900)} {begin}\n{bodyLine}\n{bodyLine}\n{end} keep it safe.";
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        await ScreenIn(world, host, thread, text, null, null, null);

        var request = judge.Requests.Should().ContainSingle().Subject;

        foreach (var value in request.State.Values)
        {
            value.Should().NotContain(begin).And.NotContain(bodyLine);
        }

        request.State["message"].Should().Contain(Redactor.Mark);
        request.State["message"].Length.Should().BeLessThanOrEqualTo(RuleSuggestions.MaxMessageCharacters);
    }

    [Fact]
    public async Task A_token_that_straddles_the_cut_is_never_sent()
    {
        // The token starts just before the 4,000-character cut and ends after it.
        // The token is put together at run time, so this file holds nothing a scanner could match.
        var prefix = "gh";
        var tokenPrefix = $"{prefix}p_";
        var token = $"{tokenPrefix}{new string('q', 36)}";
        var text = $"{Sentence} {new string('x', 3_980 - Sentence.Length)}{token} at the end.";
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        await ScreenIn(world, host, thread, text, null, null, null);

        var request = judge.Requests.Should().ContainSingle().Subject;

        foreach (var value in request.State.Values)
        {
            value.Should().NotContain(tokenPrefix).And.NotContain("qqqq");
        }

        request.State["message"].Should().Contain(Redactor.Mark);
        request.State["message"].Length.Should().BeLessThanOrEqualTo(RuleSuggestions.MaxMessageCharacters);
    }

    [Fact]
    public async Task A_card_answer_is_never_sent_to_the_model()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        var stored = await ScreenIn(world, host, thread, Sentence, null, null,
        [
            new TextPart(Sentence),
            new AnswerPart(Guid.CreateVersion7(), [0], null, null, null),
        ]);

        judge.Requests.Should().BeEmpty();
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task A_longer_message_is_sent_on_its_first_four_thousand_characters()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        await ScreenIn(world, host, thread, $"{Sentence} {new string('x', 20_000)}", null, null, null);

        judge.Requests.Should().ContainSingle().Which.State["message"].Length
            .Should().BeLessThanOrEqualTo(RuleSuggestions.MaxMessageCharacters);
    }

    [Fact]
    public async Task The_decision_model_is_asked_under_the_spaces_outbound_policy()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer(standing: 0.20) };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        await ScreenIn(world, host, thread, Sentence, null, null, null);
        var open = await world.Transact(services => services.GetRequiredService<PolicyService>().GetEffective(world.SpaceId, RunWorld.Token));

        judge.Policies.Should().ContainSingle().Which.Should().Be(open);
        open.AllowPrivateAddresses.Should().BeTrue();

        await world.Read(async db =>
        {
            (await db.Spaces.SingleAsync(found => found.Id == world.SpaceId, RunWorld.Token)).Settings =
                new SpaceSettings { AllowPrivateAddresses = false };
            return true;
        });
        await ScreenIn(world, host, await world.NewThread(), "Always tell me before you delete a file.", null, null, null);
        var closed = await world.Transact(services => services.GetRequiredService<PolicyService>().GetEffective(world.SpaceId, RunWorld.Token));

        judge.Policies.Should().HaveCount(2);
        judge.Policies[1]!.Should().Be(closed);
        closed.AllowPrivateAddresses.Should().BeFalse();
    }

    [Fact]
    public async Task Only_enabled_rules_are_sent()
    {
        const string EnabledRule = "Ask before sending mail";
        const string DisabledRule = "Pay every invoice on sight";
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        await world.Read(db =>
        {
            db.BotRules.Add(new BotRule
            {
                BotId = world.BotId,
                Name = EnabledRule,
                Enabled = true,
                Checkpoint = RuleCheckpoint.BeforeTool,
                Effect = RuleEffect.Ask,
                Conditions = [new RuleCondition { Kind = RuleConditionKind.Judged, Statement = EnabledRule }],
            });
            db.BotRules.Add(new BotRule
            {
                BotId = world.BotId,
                Name = DisabledRule,
                Enabled = false,
                Checkpoint = RuleCheckpoint.BeforeTool,
                Effect = RuleEffect.Block,
                Conditions = [new RuleCondition { Kind = RuleConditionKind.Judged, Statement = DisabledRule }],
            });
            return Task.FromResult(true);
        });
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();

        await ScreenIn(world, host, thread, Sentence, null, null, null);

        var rules = judge.Requests.Should().ContainSingle().Subject.State["rules"];
        rules.Should().Contain(EnabledRule);
        rules.Should().NotContain(DisabledRule);
    }

    [Fact]
    public async Task A_declined_sentence_stays_in_the_choices_and_a_pick_of_it_stores_nothing()
    {
        const string Other = "Mail Sam the invoice.";
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        await StoreSuggestion(world, thread, Sentence, RuleSuggestionStatus.Declined);

        var stored = await ScreenIn(world, host, thread, $"{Sentence} {Other}", null, null, null);

        var request = judge.Requests.Should().ContainSingle().Subject;
        request.Questions.Should().ContainSingle(question => question.Name == "sentence").Which.Choices.Should().Equal("s1", "s2");
        request.State["sentences"].Should().Contain(Sentence).And.Contain(Other);
        stored.Should().BeEmpty();
    }

    [Fact]
    public async Task An_even_split_on_a_choice_stores_nothing()
    {
        var asked = false;
        var stored = await ScreenInNewThread((request, token) =>
        {
            asked = true;
            return Answer(whenPicked: 0.50)(request, token);
        });

        asked.Should().BeTrue();
        stored.Should().BeEmpty();
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task A_message_deleted_or_withheld_while_the_model_answers_stores_no_suggestion(bool withhold)
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var scripted = Answer();
        var judge = new ScriptedDecisionModel
        {
            Answer = async (request, cancellationToken) =>
            {
                started.TrySetResult();
                await release.Task;
                return await scripted(request, cancellationToken);
            },
        };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        var (runId, messageId) = await SeedRunAndMessage(world, thread, Sentence, null, null, null);

        await using var scope = host.Services.CreateAsyncScope();
        var screening = scope.ServiceProvider.GetRequiredService<RuleSuggestions>().Screen(
            new ScreenRequest(world.SpaceId, world.UserId, thread, messageId, runId, runId, world.BotId),
            RunWorld.Token);

        try
        {
            await started.Task.WaitAsync(patience, RunWorld.Token);
            await world.Transact(async services =>
            {
                if (withhold)
                {
                    var message = await services.GetRequiredService<DroverDbContext>().Messages
                        .SingleAsync(found => found.Id == messageId, RunWorld.Token);
                    message.Withheld = true;
                    return true;
                }

                await services.GetRequiredService<MessageRepository>().MarkDeleted(thread, [messageId], DateTimeOffset.UtcNow, RunWorld.Token);
                return true;
            });
        }
        finally
        {
            release.TrySetResult();
        }

        await screening;
        (await Stored(world, messageId)).Should().BeEmpty();
        (await world.ReadUsage(runId)).Should().Contain(record => record.Model == "scripted-judge");
    }

    [Fact]
    public async Task Listing_a_threads_suggestions_reads_them_in_the_open_tenant_scope()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        var stored = await ScreenIn(world, host, thread, Sentence, null, null, null);
        var messageId = stored.Should().ContainSingle().Subject.MessageId;
        var stranger = Guid.CreateVersion7();

        var (author, hidden) = await world.Transact(async services =>
        {
            var threads = services.GetRequiredService<ThreadService>();

            if (await threads.ListMessages(thread, RunWorld.Token) is not { } messages)
            {
                throw new InvalidOperationException("The thread should be visible to its owner.");
            }

            var forAuthor = await threads.SuggestionBriefs(messages, world.UserId, RunWorld.Token);
            var forStranger = await threads.SuggestionBriefs(messages, stranger, RunWorld.Token);
            return (forAuthor, forStranger);
        });

        author.Should().ContainKey(messageId);
        author[messageId].Sentence.Should().Be(Sentence);
        hidden.Should().BeEmpty();
    }

    #endregion

    #region The Run

    [Fact]
    public async Task The_first_model_call_does_not_wait_for_the_screening()
    {
        var held = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var answered = Answer();
        var judge = new ScriptedDecisionModel
        {
            Answer = async (request, cancellationToken) =>
            {
                await held.Task;
                return await answered(request, cancellationToken);
            },
        };
        var script = new ScriptedModel([new TextOutput("A reply.")]);
        await using var world = await RunWorld.Create(postgres, script, new TestTools());
        var host = world.StartHost(replaceServices: judge.InEverySpace());

        var post = await world.PostRaw(await world.NewThread(), Sentence, through: host);

        (await world.WaitForStatus(post.Run!.Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        held.Task.IsCompleted.Should().BeFalse("the run answered while the decision model had not answered yet");
        held.SetResult();
    }

    [Fact]
    public async Task A_queued_message_is_screened_on_the_run_it_starts()
    {
        var hold = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(
            postgres,
            new ScriptedModel([new TextOutput("Noted.")], [new TextOutput("Noted.")]),
            new TestTools());
        world.Model.BeforeCall = call => call == 0 ? hold.Task : Task.CompletedTask;
        var host = world.StartHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewSharedThread();
        var member = await world.AddMember(MembershipRole.Member);

        var memberPost = await world.PostRaw(thread, "Hello from the member.", through: host, asUser: member);
        memberPost.Problem.Should().Be(PostProblem.None, memberPost.Detail);
        var memberRun = memberPost.Run!.Id;
        var adminPost = await world.PostRaw(thread, Sentence, through: host, steer: false);
        adminPost.Problem.Should().Be(PostProblem.None, adminPost.Detail);
        adminPost.Run!.Id.Should().Be(memberRun);
        hold.SetResult();

        (await world.WaitForStatus(memberRun, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        Run adminRun;
        var watch = Stopwatch.StartNew();

        while (true)
        {
            if ((await world.ReadRuns(thread)).FirstOrDefault(run => run.Id != memberRun) is { } found)
            {
                adminRun = found;
                break;
            }

            (watch.Elapsed < patience).Should().BeTrue("the admin's message should start its own run");
            await Task.Delay(50, RunWorld.Token);
        }

        adminRun.PrincipalUserId.Should().Be(world.UserId);
        adminRun.TriggerMessageId.Should().Be(adminPost.Message!.Id);
        (await world.WaitForStatus(adminRun.Id, RunStatus.Completed, RunStatus.Failed)).Status.Should().Be(RunStatus.Completed);
        var suggestion = (await WaitForSuggestions(world, adminPost.Message!.Id)).Should().ContainSingle().Subject;

        (await world.ReadEvents(adminRun.Id))
            .Where(stored => stored.Type == RunEventTypes.RuleSuggested)
            .Select(RunWorld.Data<RuleSuggested>)
            .Should().ContainSingle()
            .Which.Should().Be(new RuleSuggested(suggestion.Id, suggestion.MessageId));
        (await world.ReadEvents(memberRun)).Should().NotContain(stored => stored.Type == RunEventTypes.RuleSuggested);
        (await world.ReadUsage(adminRun.Id)).Should().Contain(record => record.Model == "scripted-judge");
        (await world.ReadUsage(memberRun)).Should().NotContain(record => record.Model == "scripted-judge");
    }

    [Fact]
    public async Task A_suggestion_stored_while_its_run_ends_waits_for_the_run_and_neither_is_lost()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        var (runId, messageId) = await SeedRunAndMessage(world, thread, Sentence, null, null, null);
        Task? screening = null;

        // A worker ending the run holds the run row, as its event writes do, and then locks the thread. The screening
        // stores its card at that moment: it must wait for the run without holding the thread, or the two deadlock
        // and one of them is lost.
        var ended = await world.Transact(async services =>
        {
            await services.GetRequiredService<DroverDbContext>().Database
                .ExecuteSqlAsync($"UPDATE runs SET last_event_seq = last_event_seq WHERE id = {runId}", RunWorld.Token);
            screening = Task.Run(async () =>
            {
                await using var scope = host.Services.CreateAsyncScope();
                await scope.ServiceProvider.GetRequiredService<RuleSuggestions>().Screen(
                    new ScreenRequest(world.SpaceId, world.UserId, thread, messageId, runId, runId, world.BotId),
                    RunWorld.Token);
            });
            await world.WaitForALockWait();
            return await services.GetRequiredService<ThreadRepository>().GetThreadForUpdate(thread, RunWorld.Token);
        });
        await screening!.WaitAsync(patience, RunWorld.Token);

        ended.Should().NotBeNull("the run's end took the thread without a deadlock");
        (await Stored(world, messageId)).Should().ContainSingle("the card waited for the run and was stored after it");
    }

    #endregion

    #region Sandbox Fixtures

    // One scripted answer for everything the screening asks, and for the two questions a judged rule check asks.
    private static Func<DecisionRequest, CancellationToken, Task<DecisionAnswer>> Answer(
        double standing = 0.97,
        double sentence = 0.95,
        double selfContained = 0.95,
        double covered = 0.05,
        double whenPicked = 0.9) =>
        (request, _) => Task.FromResult(new DecisionAnswer(
            request.Questions.ToDictionary(
                question => question.Name,
                question => question.Name switch
                {
                    "standing" => new DecisionResult { Yes = standing },
                    "sentence" => new DecisionResult
                    {
                        Choices = Choices(question.Choices, KeyOf(request, Sentence) ?? string.Empty, sentence),
                    },
                    "self_contained" => new DecisionResult { Yes = selfContained },
                    "covered" => new DecisionResult { Yes = covered },
                    "when" => new DecisionResult { Choices = Choices(question.Choices, "before a tool is used", whenPicked) },
                    "then" => new DecisionResult { Choices = Choices(question.Choices, "ask me first", 0.9) },
                    "scope" => new DecisionResult { Choices = Choices(question.Choices, "only tools that change something", 0.9) },
                    var name when name.EndsWith("_applies", StringComparison.Ordinal) => new DecisionResult { Yes = 0.95 },
                    var name when name.EndsWith("_met", StringComparison.Ordinal) => new DecisionResult { Yes = 0.05 },
                    _ => new DecisionResult { Yes = 0.5 },
                }),
            130));

    /// <summary>One scripted answer, with the pick on the sentence the caller names, at high confidence.</summary>
    private static Func<DecisionRequest, CancellationToken, Task<DecisionAnswer>> AnswerPicking(Func<DecisionRequest, string?> pick) =>
        (request, _) => Task.FromResult(new DecisionAnswer(
            request.Questions.ToDictionary(
                question => question.Name,
                question => question.Name switch
                {
                    "standing" => new DecisionResult { Yes = 0.97 },
                    "sentence" => new DecisionResult { Choices = Choices(question.Choices, pick(request) ?? string.Empty, 0.99) },
                    "self_contained" => new DecisionResult { Yes = 0.95 },
                    "covered" => new DecisionResult { Yes = 0.05 },
                    "when" => new DecisionResult { Choices = Choices(question.Choices, "before a tool is used", 0.9) },
                    "then" => new DecisionResult { Choices = Choices(question.Choices, "ask me first", 0.9) },
                    "scope" => new DecisionResult { Choices = Choices(question.Choices, "only tools that change something", 0.9) },
                    _ => new DecisionResult { Yes = 0.5 },
                }),
            130));

    private static string? KeyOf(DecisionRequest request, string sentence)
    {
        if (!request.State.TryGetValue("sentences", out var numbered))
        {
            return null;
        }

        foreach (var line in numbered.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            var split = line.IndexOf(". ", StringComparison.Ordinal);

            if (split > 0 && line[(split + 2)..] == sentence)
            {
                return line[..split];
            }
        }

        return null;
    }

    private static Dictionary<string, double> Choices(IReadOnlyList<string> options, string pick, double weight)
    {
        var rest = options.Where(option => option != pick).ToList();
        var spread = rest.Count == 0 ? 0 : Math.Round((1 - weight) / rest.Count, 4);
        return options.ToDictionary(option => option, option => option == pick ? weight : spread);
    }

    private static string StatementKey(string statement) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(statement.Trim().ToLowerInvariant()))).ToLowerInvariant();

    /// <summary>
    /// Stores a suggestion on a real message of the thread. The foreign key requires that message, and the same
    /// audience as the thread.
    /// </summary>
    private static Task<bool> StoreSuggestion(RunWorld world, Guid threadId, string statement, RuleSuggestionStatus status) =>
        world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var thread = await db.Threads.SingleAsync(found => found.Id == threadId, RunWorld.Token);
            var message = new Message
            {
                SpaceId = world.SpaceId,
                AudienceUserId = thread.AudienceUserId,
                ThreadId = thread.Id,
                Position = 2,
                Role = MessageRole.User,
                AuthorUserId = world.UserId,
                Parts = [new TextPart(statement)],
                CreatedAt = DateTimeOffset.UtcNow,
            };
            db.Messages.Add(message);
            db.RuleSuggestions.Add(new RuleSuggestion
            {
                SpaceId = world.SpaceId,
                AudienceUserId = thread.AudienceUserId,
                ThreadId = thread.Id,
                MessageId = message.Id,
                BotId = world.BotId,
                UserId = world.UserId,
                Statement = statement,
                StatementKey = StatementKey(statement),
                Checkpoint = RuleCheckpoint.BeforeTool,
                Effect = RuleEffect.Ask,
                ToolScope = RuleSuggestionScope.Changes,
                Status = status,
                DecidedAt = status is RuleSuggestionStatus.Waiting ? null : DateTimeOffset.UtcNow,
                CreatedAt = DateTimeOffset.UtcNow,
            });
            await db.SaveChangesAsync(RunWorld.Token);
            return true;
        });

    private async Task<List<RuleSuggestion>> ScreenInNewThread(
        Func<DecisionRequest, CancellationToken, Task<DecisionAnswer>> answer,
        string text = Sentence)
    {
        var judge = new ScriptedDecisionModel { Answer = answer };
        await using var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        return await ScreenIn(world, host, thread, text, null, null, null);
    }

    private static async Task<List<RuleSuggestion>> ScreenIn(
        RunWorld world,
        EngineHost host,
        Guid threadId,
        string text,
        Guid? author = null,
        Guid? scheduleId = null,
        List<MessagePart>? parts = null)
    {
        var (runId, messageId) = await SeedRunAndMessage(world, threadId, text, author, scheduleId, parts);
        await using var scope = host.Services.CreateAsyncScope();
        var screener = scope.ServiceProvider.GetRequiredService<RuleSuggestions>();
        await screener.Screen(
            new ScreenRequest(world.SpaceId, author ?? world.UserId, threadId, messageId, runId, runId, world.BotId),
            RunWorld.Token);
        return await Stored(world, messageId);
    }

    private static async Task<(Guid RunId, Guid MessageId)> SeedRunAndMessage(
        RunWorld world,
        Guid threadId,
        string text,
        Guid? author,
        Guid? scheduleId,
        List<MessagePart>? parts)
    {
        var authorId = author ?? world.UserId;
        return await world.Transact(async services =>
        {
            var db = services.GetRequiredService<DroverDbContext>();
            var thread = await db.Threads.SingleAsync(found => found.Id == threadId, RunWorld.Token);
            var run = new Run
            {
                SpaceId = world.SpaceId,
                ThreadId = threadId,
                BotId = world.BotId,
                PrincipalUserId = authorId,
                Trigger = RunTrigger.Message,
                Depth = 0,
            };
            run.RootRunId = run.Id;
            db.Runs.Add(run);
            var message = new Message
            {
                SpaceId = world.SpaceId,
                AudienceUserId = thread.AudienceUserId,
                ThreadId = threadId,
                Position = 1,
                Role = MessageRole.User,
                AuthorUserId = authorId,
                ScheduleId = scheduleId,
                Parts = parts ?? [new TextPart(text)],
                CreatedAt = DateTimeOffset.UtcNow,
            };
            db.Messages.Add(message);
            await db.SaveChangesAsync(RunWorld.Token);
            return (run.Id, message.Id);
        });
    }

    private static Task<List<RuleSuggestion>> Stored(RunWorld world, Guid messageId) =>
        world.Read(db => db.RuleSuggestions.Where(suggestion => suggestion.MessageId == messageId).ToListAsync(RunWorld.Token));

    private static Task<List<RuleSuggestion>> AllSuggestions(RunWorld world) =>
        world.Read(db => db.RuleSuggestions.ToListAsync(RunWorld.Token));

    private static async Task<List<RuleSuggestion>> WaitForSuggestions(RunWorld world, Guid messageId)
    {
        var watch = Stopwatch.StartNew();

        while (true)
        {
            var found = await Stored(world, messageId);

            if (found.Count > 0 || watch.Elapsed > patience)
            {
                return found;
            }

            await Task.Delay(50, RunWorld.Token);
        }
    }

    private async Task<RunWorld> WorldWithStoredSuggestion()
    {
        var judge = new ScriptedDecisionModel { Answer = Answer() };
        var world = await RunWorld.Create(postgres, new ScriptedModel([new TextOutput("Noted.")]), new TestTools());
        var host = world.IdleHost(replaceServices: judge.InEverySpace());
        var thread = await world.NewThread();
        await ScreenIn(world, host, thread, Sentence, null, null, null);
        return world;
    }

    private static Task<RuleSuggestion> Stored(RunWorld world) =>
        world.Read(db => db.RuleSuggestions.OrderByDescending(suggestion => suggestion.CreatedAt).FirstAsync(RunWorld.Token));

    private static Task<SuggestionAnswer> Answer(RunWorld world, RuleSuggestion suggestion, bool yes) =>
        world.WithService((RuleSuggestions services) => services.Answer(world.SpaceId, world.UserId, MembershipRole.Owner, suggestion.Id, yes, allBots: false, RunWorld.Token));

    private static async Task GrantEveryTool(RunWorld world)
    {
        foreach (var tool in world.Tools.All.Where(tool => tool.Sensitivity is not ToolSensitivity.Read))
        {
            await world.Grant(tool.Name, GrantEffect.Allow);
        }
    }

    #endregion
}
