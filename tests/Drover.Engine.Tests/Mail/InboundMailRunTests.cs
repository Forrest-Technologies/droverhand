namespace Drover.Engine.Tests.Mail;

/// <summary>
/// The mailbox pass: what it acknowledges, what it keeps for another try, and what it lets go after the limit. A
/// message that names no routine, or cannot be read, is done at once. A conversation wait is kept, so a message is not
/// lost, and a message that never finishes cannot stop the mailbox.
/// </summary>
public sealed class InboundMailRunTests(PostgresServer postgres)
{
    #region Private Fields

    private const string Prompt = "Read the invoice and tell me what it asks for.";

    #endregion

    #region Acknowledging

    [Fact]
    public async Task A_message_that_names_no_routine_is_acknowledged_and_starts_nothing()
    {
        await using var world = await CreateWorld();
        var host = world.IdleHost();
        var mail = new FakeInboundMail();
        mail.Deliver(Message("unknown", "nobody@mail.example.test", "unknown"));
        var run = RunOf(host);

        (await run.ReadOnce(mail, RunWorld.Token)).Should().Be(1);

        (await mail.Read(10, RunWorld.Token)).Should().BeEmpty("an address that names no routine is not kept");
        (await world.Read(db => db.Runs.AnyAsync(RunWorld.Token))).Should().BeFalse();
    }

    [Fact]
    public async Task A_message_with_no_address_is_acknowledged_as_handled()
    {
        await using var world = await CreateWorld();
        var host = world.IdleHost();
        var mail = new FakeInboundMail();
        mail.Deliver(Message("malformed", "not-an-address", "malformed"));
        var run = RunOf(host);

        await run.ReadOnce(mail, RunWorld.Token);

        (await mail.Read(10, RunWorld.Token)).Should().BeEmpty();
        (await world.Read(db => db.Runs.AnyAsync(RunWorld.Token))).Should().BeFalse();
    }

    [Fact]
    public async Task A_message_that_starts_a_run_is_acknowledged_once()
    {
        await using var world = await CreateWorld();
        var host = world.IdleHost();
        var routine = await AddEmailRoutine(world);
        var mail = new FakeInboundMail();
        mail.Deliver(Message("started", routine.EmailAddress!, "started"));
        var run = RunOf(host);

        await run.ReadOnce(mail, RunWorld.Token);

        (await world.Read(db => db.Runs.CountAsync(RunWorld.Token))).Should().Be(1);
        (await mail.Read(10, RunWorld.Token)).Should().BeEmpty();
    }

    #endregion

    #region Keeping For Another Try

    [Fact]
    public async Task A_message_the_server_could_not_finish_is_kept_and_let_go_with_a_warning_after_the_limit()
    {
        await using var world = await CreateWorld();
        var host = world.IdleHost();
        var routine = await AddEmailRoutine(world);
        var mail = new FakeInboundMail();

        // The first message starts a run, the second waits behind it, and the third finds its earlier message still
        // waiting, which is the conversation wait that is retried rather than dropped.
        mail.Deliver(Message("first", routine.EmailAddress!, "first"));
        mail.Deliver(Message("second", routine.EmailAddress!, "second"));
        mail.Deliver(Message("third", routine.EmailAddress!, "third"));
        var log = new RecordingLogger<InboundMailRun>();
        var run = new InboundMailRun(
            host.Services.GetRequiredService<RoutineMail>(),
            Options.Create(new InboundMailOptions { MaxAttempts = 3, RememberedMessages = 10, BatchSize = 10 }),
            log);

        await run.ReadOnce(mail, RunWorld.Token);
        var afterFirst = await mail.Read(10, RunWorld.Token);
        await run.ReadOnce(mail, RunWorld.Token);
        var afterSecond = await mail.Read(10, RunWorld.Token);
        await run.ReadOnce(mail, RunWorld.Token);
        var afterThird = await mail.Read(10, RunWorld.Token);

        afterFirst.Select(message => message.MessageId).Should().Equal("third");
        afterSecond.Select(message => message.MessageId).Should().Equal("third");
        afterThird.Should().BeEmpty("the third try is the limit, and the message is let go");
        log.Lines.Should().Contain(line => line.Contains("could not be handled after 3 tries", StringComparison.Ordinal));
        log.Lines.Should().NotContain(line => line.Contains(routine.EmailAddress!, StringComparison.Ordinal), "the warning names no address");
        (await world.Read(db => db.Runs.CountAsync(RunWorld.Token))).Should().Be(1);
    }

    [Fact]
    public void The_attempt_map_is_bounded_and_forgets_the_oldest_key()
    {
        var attempts = new MailAttempts(2);

        attempts.Remember("a", 1);
        attempts.Remember("b", 1);
        attempts.Remember("c", 1);

        attempts.Count.Should().Be(2);
        attempts.Start("a").Should().Be(1, "the oldest key was forgotten");
        attempts.Start("b").Should().Be(2);
        attempts.Start("c").Should().Be(2);
        attempts.Forget("b");
        attempts.Start("b").Should().Be(1);
    }

    #endregion

    #region Private Methods

    private async Task<RunWorld> CreateWorld() =>
        await RunWorld.Create(postgres, new ScriptedModel(), everyHost: services =>
        {
            services.Configure<InboundMailOptions>(options => options.Domain = "mail.example.test");
            services.AddSingleton<FakeInboundMail>();
            services.AddSingleton<IInboundMail>(provider => provider.GetRequiredService<FakeInboundMail>());
        });

    private static InboundMailRun RunOf(EngineHost host) =>
        new(
            host.Services.GetRequiredService<RoutineMail>(),
            Options.Create(new InboundMailOptions { MaxAttempts = 3, RememberedMessages = 10, BatchSize = 10 }),
            new RecordingLogger<InboundMailRun>());

    private static Task<ScheduleChange> AddEmailRoutine(RunWorld world) =>
        world.Transact(services => services.GetRequiredService<ScheduleService>().Create(
            world.BotId,
            new ScheduleEdit(
                string.Empty,
                string.Empty,
                Prompt,
                ScheduleThreadMode.SameThread,
                true,
                Trigger: ScheduleTrigger.Email,
                EmailSenderRule: EmailSenderRule.Anyone),
            world.UserId,
            RunWorld.Token));

    private static InboundMessage Message(string id, string to, string text) => new(
        id,
        "sender@example.test",
        null,
        to,
        "An invoice",
        text,
        null,
        []);

    #endregion
}
