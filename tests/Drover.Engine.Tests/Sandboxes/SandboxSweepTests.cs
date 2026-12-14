namespace Drover.Engine.Tests.Sandboxes;

/// <summary>
/// What happens to a sandbox nobody will come back for, over PostgreSQL and the real engine, against a provider in
/// memory: a removed bot's sandbox is retired, paused, and destroyed when its retention is over; a member that leaves
/// a shared sandbox only loses it; a creation left behind stops blocking its bot; and one sandbox the provider cannot
/// destroy waits its turn without holding up the rest. The sweep runs as if at a later moment where a test needs it.
/// </summary>
public sealed class SandboxSweepTests(PostgresServer postgres)
{
    #region Private Fields

    /// <summary>The default days a retired sandbox is kept, mirroring <see cref="PolicyService.DefaultSandboxRetentionDays"/>.</summary>
    private static readonly TimeSpan retention = TimeSpan.FromDays(PolicyService.DefaultSandboxRetentionDays);

    #endregion

    #region Removing A Bot

    [Fact]
    public async Task A_removed_bots_sandbox_is_retired_paused_at_once_and_destroyed_with_its_token_when_its_retention_is_over()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/home/user/notes.txt", "keep me", RunWorld.Token);
        var made = await ReadSandbox(world, world.BotId);

        await Remove(world, world.BotId);
        var retired = await ReadSandbox(world, world.BotId);
        var now = await Sweep(world, provider, TimeSpan.Zero);
        var paused = await ReadSandbox(world, world.BotId);
        var nothingMore = await Sweep(world, provider, TimeSpan.FromDays(6));
        var whenDue = await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));
        var destroyed = await ReadSandbox(world, world.BotId);

        retired.State.Should().Be(SandboxState.Retiring);
        retired.RetireAfter.Should().BeCloseTo(DateTimeOffset.UtcNow + retention, TimeSpan.FromMinutes(1), "kept for the retention period");
        now.Should().Be(1);
        paused.State.Should().Be(SandboxState.Retiring, "a person can still recover its files");
        paused.AccessSecretId.Should().Be(made.AccessSecretId);
        provider.Pauses.Should().ContainSingle();
        nothingMore.Should().Be(0, "a paused sandbox is not paused again, and it is not due yet");
        whenDue.Should().Be(1);
        provider.Only().State.Should().Be(ProviderSandboxState.Gone);
        destroyed.State.Should().Be(SandboxState.Destroyed);
        destroyed.AccessSecretId.Should().BeNull();
        (await world.Read(db => db.Secrets.AnyAsync(secret => secret.Id == made.AccessSecretId, RunWorld.Token))).Should().BeFalse("its token is deleted");
        provider.Pauses.Concat(provider.Destroys).Should().OnlyContain(
            handle => handle.AccessToken.Length == 0 && handle.SharingGroupId == world.BotId && handle.SpaceId == world.SpaceId,
            "the sweep never reveals a token: pausing and destroying need none");
    }

    [Fact]
    public async Task A_member_that_is_removed_loses_a_shared_sandbox_which_carries_on_for_the_rest()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Named);
        var member = await AddBot(world, "member", null, SandboxPolicy.Private);
        await world.Read(db =>
        {
            db.BotSandboxShares.Add(new BotSandboxShare { BotId = world.BotId, SharedWithBotId = member });
            return Task.FromResult(true);
        });
        var ownerHandle = await world.Read(db => db.Bots.Where(bot => bot.Id == world.BotId).Select(bot => bot.Handle).SingleAsync(RunWorld.Token));
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, member), ownerHandle, "/w/shared.txt", "ours", RunWorld.Token);
        await broker.WriteFile(Call(world, member), null, "/w/own.txt", "mine", RunWorld.Token);
        var shared = await ReadSandbox(world, world.BotId);

        await Remove(world, member);
        await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));
        var fromTheOwner = await broker.ReadFile(Call(world, world.BotId), null, "/w/shared.txt", RunWorld.Token);
        var fromTheMember = () => broker.ReadFile(Call(world, member), ownerHandle, "/w/shared.txt", RunWorld.Token);

        fromTheOwner.Content.Should().Be("ours");
        (await ReadSandbox(world, world.BotId)).Should().Match<Sandbox>(sandbox => sandbox.Id == shared.Id && sandbox.State == SandboxState.Running);
        await fromTheMember.Should().ThrowAsync<BuiltinToolException>("a removed bot can do nothing");
        (await world.Read(db => db.BotSandboxShares.AnyAsync(share => share.SharedWithBotId == member, RunWorld.Token))).Should().BeFalse();
        (await ReadSandbox(world, member)).State.Should().Be(SandboxState.Destroyed, "the member's own sandbox goes the way of any removed bot's");
        provider.Destroys.Should().ContainSingle().Which.SharingGroupId.Should().Be(member);
    }

    #endregion

    #region Changing A Bot's Policy

    [Fact]
    public async Task A_bot_set_to_no_sandbox_has_its_sandbox_retired_paused_and_destroyed_after_its_retention()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/home/user/notes.txt", "keep me", RunWorld.Token);
        var made = await ReadSandbox(world, world.BotId);

        var saved = await SetPolicy(world, world.BotId, SandboxPolicy.None);
        var retired = await ReadSandbox(world, world.BotId);
        var now = await Sweep(world, provider, TimeSpan.Zero);
        var paused = await ReadSandbox(world, world.BotId);
        var whenDue = await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));
        var destroyed = await ReadSandbox(world, world.BotId);

        saved.Problem.Should().BeNull();
        retired.Id.Should().Be(made.Id);
        retired.State.Should().Be(SandboxState.Retiring, "a bot with no sandbox no longer owns the one it had");
        retired.RetireAfter.Should().BeCloseTo(DateTimeOffset.UtcNow + retention, TimeSpan.FromMinutes(1), "kept for the retention period");
        now.Should().Be(1);
        paused.State.Should().Be(SandboxState.Retiring, "a person can still recover its files");
        provider.Pauses.Should().ContainSingle().Which.SharingGroupId.Should().Be(world.BotId);
        whenDue.Should().Be(1);
        provider.Only().State.Should().Be(ProviderSandboxState.Gone);
        destroyed.State.Should().Be(SandboxState.Destroyed);
        destroyed.AccessSecretId.Should().BeNull();
        (await world.Read(db => db.Secrets.AnyAsync(secret => secret.Id == made.AccessSecretId, RunWorld.Token))).Should().BeFalse("its token is deleted");
        (await Retired(world, "bot.updated", world.BotId)).Should().Equal(world.BotId);
    }

    [Fact]
    public async Task A_parent_that_starts_sharing_with_its_subtree_retires_the_sandboxes_of_the_bots_beneath_it()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var first = await AddChild(world, "first", world.BotId, SandboxPolicy.Subtree);
        var second = await AddChild(world, "second", world.BotId, SandboxPolicy.Subtree);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();

        foreach (var bot in new[] { world.BotId, first, second })
        {
            await broker.WriteFile(Call(world, bot), null, "/w/own.txt", bot.ToString(), RunWorld.Token);
        }

        var parentsBefore = await ReadSandbox(world, world.BotId);
        var saved = await SetPolicy(world, world.BotId, SandboxPolicy.Subtree);
        await broker.WriteFile(Call(world, first), null, "/w/from-first.txt", "shared now", RunWorld.Token);
        var fromTheParent = await broker.ReadFile(Call(world, world.BotId), null, "/w/from-first.txt", RunWorld.Token);

        saved.Problem.Should().BeNull();
        (await ReadSandbox(world, first)).State.Should().Be(SandboxState.Retiring);
        (await ReadSandbox(world, second)).State.Should().Be(SandboxState.Retiring);
        (await ReadSandbox(world, world.BotId)).Should().Match<Sandbox>(
            sandbox => sandbox.Id == parentsBefore.Id && sandbox.State == SandboxState.Running, "the parent still owns its own");
        fromTheParent.Content.Should().Be("shared now", "a child's next command runs in the parent's sandbox");
        (await world.Read(db => db.Sandboxes.CountAsync(sandbox => sandbox.OwnerBotId == first, RunWorld.Token))).Should().Be(1, "the child made no new one");
        (await Retired(world, "bot.updated", world.BotId)).Should().BeEquivalentTo([first, second]);
    }

    [Fact]
    public async Task A_private_child_keeps_its_live_sandbox_until_it_joins_the_parents_share()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var child = await AddChild(world, "child", world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, child), null, "/w/own.txt", "mine", RunWorld.Token);
        await broker.WriteFile(Call(world, world.BotId), null, "/w/own.txt", "ours", RunWorld.Token);

        (await SetPolicy(world, world.BotId, SandboxPolicy.Subtree)).Problem.Should().BeNull();
        (await ReadSandbox(world, child)).State.Should().Be(SandboxState.Running);
        (await broker.ReadFile(Call(world, child), null, "/w/own.txt", RunWorld.Token)).Content.Should().Be("mine");

        (await SetPolicy(world, child, SandboxPolicy.Subtree)).Problem.Should().BeNull();
        (await ReadSandbox(world, child)).State.Should().Be(SandboxState.Retiring);
        (await broker.ReadFile(Call(world, child), null, "/w/own.txt", RunWorld.Token)).Content.Should().Be("ours");
    }

    [Fact]
    public async Task A_first_sandbox_inserted_during_a_subtree_save_is_retired_paused_and_destroyed()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var child = await AddChild(world, "child", world.BotId, SandboxPolicy.Subtree);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        var saveReady = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var allowCommit = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);

        provider.BeforeCreate = async (_, _) =>
            (await world.CountOpenTransactions()).Should().Be(1, "only the policy save has an open transaction");
        provider.BeforePause = async (_, _) => (await world.CountOpenTransactions()).Should().Be(0);

        var saving = SetPolicy(world, world.BotId, SandboxPolicy.Subtree, beforeCommit: () =>
        {
            saveReady.SetResult();
            return allowCommit.Task.WaitAsync(TimeSpan.FromMinutes(1), RunWorld.Token);
        });
        await saveReady.Task.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var creating = broker.WriteFile(Call(world, child), null, "/w/own.txt", "made", RunWorld.Token);

        try
        {
            await world.WaitForALockWait();
            provider.Only().State.Should().Be(ProviderSandboxState.Running);
            creating.IsCompleted.Should().BeFalse("finalizing creation must wait for the policy save");
            (await ReadSandbox(world, child)).State.Should().Be(SandboxState.Creating);
        }
        finally
        {
            allowCommit.SetResult();
            await Task.WhenAll(saving, creating);
        }

        (await saving).Problem.Should().BeNull();
        (await Retired(world, "bot.updated", world.BotId)).Should().BeEmpty("the save missed the new row");
        var made = await ReadSandbox(world, child);
        var paused = await Sweep(world, provider, TimeSpan.Zero);
        var stateAfterPause = provider.Only().State;
        var beforeDue = await Sweep(world, provider, retention - TimeSpan.FromMinutes(1));
        var destroyed = await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));

        made.State.Should().Be(SandboxState.Retiring);
        made.ProviderSandboxId.Should().Be(provider.Only().Id);
        made.AccessSecretId.Should().NotBeNull();
        paused.Should().Be(1);
        stateAfterPause.Should().Be(ProviderSandboxState.Paused);
        provider.Pauses.Should().ContainSingle().Which.ProviderSandboxId.Should().Be(made.ProviderSandboxId);
        beforeDue.Should().Be(0);
        destroyed.Should().Be(1);
        provider.Destroys.Should().ContainSingle().Which.ProviderSandboxId.Should().Be(made.ProviderSandboxId);
        provider.Only().State.Should().Be(ProviderSandboxState.Gone);
        var after = await ReadSandbox(world, child);
        after.State.Should().Be(SandboxState.Destroyed);
        after.AccessSecretId.Should().BeNull();
    }

    [Fact]
    public async Task A_subtree_owner_set_to_private_keeps_its_sandbox()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Subtree);
        var child = await AddChild(world, "child", world.BotId, SandboxPolicy.Subtree);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, child), null, "/w/shared.txt", "ours", RunWorld.Token);
        var before = await ReadSandbox(world, world.BotId);

        var saved = await SetPolicy(world, world.BotId, SandboxPolicy.Private);

        saved.Problem.Should().BeNull();
        (await ReadSandbox(world, world.BotId)).Should().Match<Sandbox>(sandbox => sandbox.Id == before.Id && sandbox.State == SandboxState.Running);
        (await world.Read(db => db.Sandboxes.CountAsync(sandbox => sandbox.State == SandboxState.Retiring, RunWorld.Token))).Should().Be(0, "nothing is retired");
        (await Retired(world, "bot.updated", world.BotId)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_subtree_owner_set_to_no_sandbox_has_its_sandbox_retired()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Subtree);
        var child = await AddChild(world, "child", world.BotId, SandboxPolicy.Subtree);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, child), null, "/w/shared.txt", "ours", RunWorld.Token);

        var saved = await SetPolicy(world, world.BotId, SandboxPolicy.None);

        saved.Problem.Should().BeNull();
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Retiring);
        (await world.Read(db => db.Sandboxes.AnyAsync(sandbox => sandbox.OwnerBotId == child, RunWorld.Token))).Should().BeFalse(
            "the child gets a sandbox of its own only when it next uses one");
        (await Retired(world, "bot.updated", world.BotId)).Should().Equal(world.BotId);
    }

    [Fact]
    public async Task A_private_bot_set_to_share_by_name_keeps_its_sandbox()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/w/own.txt", "mine", RunWorld.Token);

        var saved = await SetPolicy(world, world.BotId, SandboxPolicy.Named);

        saved.Problem.Should().BeNull();
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Running);
        (await Retired(world, "bot.updated", world.BotId)).Should().BeEmpty();
    }

    [Fact]
    public async Task A_save_with_no_policy_change_waits_for_the_tree_and_retires_nothing()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/w/own.txt", "mine", RunWorld.Token);
        var locked = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var holder = world.Transact(async services =>
        {
            await services.GetRequiredService<BotRepository>().LockTree(RunWorld.Token);
            locked.TrySetResult();
            await release.Task.WaitAsync(RunWorld.Token);
            return true;
        });
        await locked.Task.WaitAsync(RunWorld.Token);

        var saving = SetPolicy(world, world.BotId, SandboxPolicy.Private);

        try
        {
            await world.WaitForALockWait();
            saving.IsCompleted.Should().BeFalse("every definition save waits for the tree lock");
        }
        finally
        {
            release.TrySetResult();
        }

        await holder;
        var same = await saving;
        same.Problem.Should().BeNull();
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Running);
        (await Retired(world, "bot.updated", world.BotId)).Should().BeEmpty();

        var changed = await SetPolicy(world, world.BotId, SandboxPolicy.None);
        changed.Problem.Should().BeNull();
        (await Retired(world, "bot.updated", world.BotId)).Should().Equal(world.BotId);
        (await world.Read(db => db.AuditLog.CountAsync(entry => entry.Action == "bot.updated", RunWorld.Token))).Should().Be(1,
            "the save with no change wrote no audit row, and the one that changed the policy did");
    }

    [Fact]
    public async Task A_sandbox_retired_while_the_provider_makes_it_stays_retiring_and_the_sweep_pauses_and_destroys_it()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        provider.BeforeCreate = async (_, _) =>
        {
            provider.BeforeCreate = null;
            (await SetPolicy(world, world.BotId, SandboxPolicy.None)).Problem.Should().BeNull();
        };

        await broker.WriteFile(Call(world, world.BotId), null, "/w/own.txt", "made", RunWorld.Token);
        var made = await ReadSandbox(world, world.BotId);
        var now = await Sweep(world, provider, TimeSpan.Zero);
        var whenDue = await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));
        var destroyed = await ReadSandbox(world, world.BotId);

        made.State.Should().Be(SandboxState.Retiring, "the bot stopped owning it while it was being made");
        made.ProviderSandboxId.Should().Be(provider.Only().Id, "the row keeps what the provider made, so the sweep can reach it");
        made.AccessSecretId.Should().NotBeNull();
        now.Should().Be(1);
        provider.Pauses.Should().ContainSingle();
        whenDue.Should().Be(1);
        provider.Only().State.Should().Be(ProviderSandboxState.Gone);
        destroyed.State.Should().Be(SandboxState.Destroyed);
        (await Retired(world, "bot.updated", world.BotId)).Should().Equal(world.BotId);
    }

    [Fact]
    public async Task A_save_that_changes_the_screen_and_the_policy_waits_for_the_tree_before_it_locks_the_sandbox()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/w/own.txt", "mine", RunWorld.Token);
        var locked = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var go = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);

        // A change to the tree that takes the tree lock first and then retires the bot's sandbox, in the order Remove does.
        var remover = world.Transact(async services =>
        {
            await services.GetRequiredService<BotRepository>().LockTree(RunWorld.Token);
            locked.TrySetResult();
            await go.Task.WaitAsync(RunWorld.Token);
            return await services.GetRequiredService<SandboxRepository>().RetireLiveForOwner(world.BotId, DateTimeOffset.UtcNow, RunWorld.Token);
        });
        await locked.Task.WaitAsync(RunWorld.Token);
        var saving = SetPolicy(world, world.BotId, SandboxPolicy.None, desktop: true);
        await Task.Delay(TimeSpan.FromMilliseconds(500), RunWorld.Token);
        go.TrySetResult();

        var retiredByTheRemover = await remover.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);
        var saved = await saving.WaitAsync(TimeSpan.FromSeconds(30), RunWorld.Token);

        retiredByTheRemover.Should().BeTrue("the save held no lock on the sandbox while it waited for the tree");
        saved.Problem.Should().BeNull();
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Retiring);
    }

    [Fact]
    public async Task Moving_a_sharing_bot_retires_its_sandbox_but_keeps_its_private_child_isolated()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Subtree);
        var mover = await AddBot(world, "mover", null, SandboxPolicy.Subtree);
        var beneath = await AddChild(world, "beneath", mover, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();

        foreach (var bot in new[] { world.BotId, mover, beneath })
        {
            await broker.WriteFile(Call(world, bot), null, "/w/own.txt", bot.ToString(), RunWorld.Token);
        }

        var moved = await world.Transact(services =>
            services.GetRequiredService<BotService>().Move(mover, world.BotId, AuditActor.Person(world.UserId), RunWorld.Token));

        moved.Problem.Should().BeNull();
        (await ReadSandbox(world, mover)).State.Should().Be(SandboxState.Retiring);
        (await ReadSandbox(world, beneath)).State.Should().Be(SandboxState.Running);
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Running);
        (await broker.ReadFile(Call(world, mover), null, "/w/own.txt", RunWorld.Token)).Content.Should().Be(world.BotId.ToString(),
            "the moving bot opted into sharing");
        (await broker.ReadFile(Call(world, beneath), null, "/w/own.txt", RunWorld.Token)).Content.Should().Be(beneath.ToString());
        (await Retired(world, "bot.moved", mover)).Should().Equal(mover);
    }

    #endregion

    #region Creations Left Behind

    [Fact]
    public async Task A_row_left_creating_is_cleared_and_its_bot_can_get_a_sandbox_again()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        var leftBehind = Guid.CreateVersion7(DateTimeOffset.UtcNow - TimeSpan.FromMinutes(20));
        var fresh = await AddBot(world, "fresh", null, SandboxPolicy.Private);
        var justStarted = Guid.CreateVersion7();
        await world.Read(db =>
        {
            db.Sandboxes.Add(NewCreatingRow(leftBehind, world.BotId));
            db.Sandboxes.Add(NewCreatingRow(justStarted, fresh));
            return Task.FromResult(true);
        });
        var blocked = () => world.Read(db =>
        {
            db.Sandboxes.Add(NewCreatingRow(Guid.CreateVersion7(), world.BotId));
            return Task.FromResult(true);
        });
        await blocked.Should().ThrowAsync<DbUpdateException>("one live row per bot");

        var first = await Sweep(world, provider, TimeSpan.Zero);
        var taken = await world.Read(db => db.Sandboxes.AsNoTracking().SingleAsync(sandbox => sandbox.Id == leftBehind, RunWorld.Token));
        var result = await broker.Run(Call(world, world.BotId), null, "echo again", null, null, RunWorld.Token);
        await Sweep(world, provider, TimeSpan.Zero);

        first.Should().Be(1, "the creation started a moment ago is left alone");
        taken.State.Should().Be(SandboxState.Retiring);
        result.ExitCode.Should().Be(0);
        var rows = await world.Read(db => db.Sandboxes.AsNoTracking().Where(sandbox => sandbox.OwnerBotId == world.BotId).ToListAsync(RunWorld.Token));
        rows.Should().HaveCount(2);
        rows.Single(sandbox => sandbox.Id == leftBehind).State.Should().Be(SandboxState.Destroyed);
        rows.Single(sandbox => sandbox.Id != leftBehind).State.Should().Be(SandboxState.Running);
        (await world.Read(db => db.Sandboxes.AsNoTracking().SingleAsync(sandbox => sandbox.Id == justStarted, RunWorld.Token))).State
            .Should().Be(SandboxState.Creating);
        provider.Created.Should().Be(1);
    }

    #endregion

    #region Failures

    [Fact]
    public async Task A_sandbox_the_provider_cannot_destroy_waits_for_a_later_pass_and_does_not_hold_up_the_others()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var other = await AddBot(world, "other", null, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.Run(Call(world, world.BotId), null, "true", null, null, RunWorld.Token);
        await broker.Run(Call(world, other), null, "true", null, null, RunWorld.Token);
        var failing = await ReadSandbox(world, world.BotId);
        provider.FailingDestroys[failing.ProviderSandboxId] = true;
        await Remove(world, world.BotId);
        await Remove(world, other);
        var due = retention + TimeSpan.FromMinutes(1);

        var first = await Sweep(world, provider, due);
        var attempts = provider.Destroys.Count;
        var again = await Sweep(world, provider, due + TimeSpan.FromMinutes(5));
        var attemptsAfterAgain = provider.Destroys.Count;
        provider.FailingDestroys.Clear();
        var later = await Sweep(world, provider, due + SandboxSweep.RetryAfter + TimeSpan.FromMinutes(1));

        first.Should().Be(1, "the other bot's sandbox is destroyed in the same pass");
        (await ReadSandbox(world, other)).State.Should().Be(SandboxState.Destroyed);
        attempts.Should().Be(2);
        again.Should().Be(0);
        attemptsAfterAgain.Should().Be(attempts, "a sandbox that failed is not tried again at once");
        later.Should().Be(1);
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Destroyed);
    }

    [Fact]
    public async Task A_use_that_ends_after_its_bot_was_removed_leaves_the_sandbox_retiring()
    {
        var provider = new FakeSandboxProvider();
        var started = new TaskCompletionSource();
        var removed = new TaskCompletionSource();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.Run(Call(world, world.BotId), null, "true", null, null, RunWorld.Token);
        provider.Behaviour = (_, _, cancellationToken) => RunUntil(started, removed.Task, cancellationToken);

        var running = broker.Run(Call(world, world.BotId), null, "sleep 1", null, null, RunWorld.Token);
        await started.Task.WaitAsync(RunWorld.Token);
        await Remove(world, world.BotId);
        removed.SetResult();
        await running;

        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Retiring, "the call that finished does not bring it back into use");
    }

    [Fact]
    public async Task A_retired_sandbox_kept_up_by_a_long_command_is_paused_by_the_next_pass()
    {
        var provider = new FakeSandboxProvider();
        var started = new TaskCompletionSource();
        var done = new TaskCompletionSource();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxSettings = bot.SandboxSettings with { IdleTimeoutMinutes = 1 };
            return true;
        });
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.Run(Call(world, world.BotId), null, "true", null, null, RunWorld.Token);
        provider.Behaviour = (_, _, cancellationToken) => RunUntil(started, done.Task, cancellationToken);

        var running = broker.Run(Call(world, world.BotId), null, "sleep 600", null, TimeSpan.FromMinutes(10), RunWorld.Token);
        await started.Task.WaitAsync(RunWorld.Token);
        await Remove(world, world.BotId);
        var paused = await Sweep(world, provider, TimeSpan.FromMinutes(5));
        done.SetResult();
        await FluentActions.Awaiting(() => running).Should().NotThrowAsync();

        paused.Should().Be(1, "five minutes in, past the idle time, the long command still keeps the sandbox up");
        provider.Pauses.Should().ContainSingle();
    }

    #endregion

    #region A Previous Provider

    [Fact]
    public async Task A_retired_sandbox_of_another_provider_is_cleared_without_a_provider_call()
    {
        var provider = new FakeSandboxProvider();
        await using var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        var host = world.StartHost();
        await host.Services.GetRequiredService<SandboxBroker>().Run(Call(world, world.BotId), null, "true", null, null, RunWorld.Token);
        await Remove(world, world.BotId);
        var old = await world.Read(async db =>
        {
            var row = await db.Sandboxes.SingleAsync(sandbox => sandbox.OwnerBotId == world.BotId, RunWorld.Token);
            row.Provider = "previous";
            return row;
        });
        provider.Named.Clear();

        var first = await Sweep(world, provider, TimeSpan.Zero);
        var cleared = await ReadSandbox(world, world.BotId);
        var second = await Sweep(world, provider, retention + TimeSpan.FromMinutes(1));

        old.State.Should().Be(SandboxState.Retiring, "the bot was removed, so its sandbox was retired");
        first.Should().Be(1, "it is cleared on the next pass, due or not");
        cleared.State.Should().Be(SandboxState.Destroyed);
        cleared.AccessSecretId.Should().BeNull();
        (await world.Read(db => db.Secrets.AnyAsync(secret => secret.Id == old.AccessSecretId, RunWorld.Token))).Should().BeFalse("its token is deleted");
        provider.Named.Should().BeEmpty("no provider is asked about a sandbox another provider made");
        provider.Pauses.Should().BeEmpty();
        provider.Destroys.Should().BeEmpty();
        second.Should().Be(0, "a cleared row is not found again");
        host.Services.GetRequiredService<SandboxAvailability>().LeftAtPreviousProvider.Should().Be(1);
    }

    #endregion

    #region A Provider With No Idle Timer

    /// <summary>A provider with no idle timer of its own, and a bot whose sandbox idles out after one minute.</summary>
    private async Task<(RunWorld World, SandboxBroker Broker)> IdleSandbox(FakeSandboxProvider provider)
    {
        var world = await SandboxWorld(provider);
        await GiveSandbox(world, world.BotId, SandboxPolicy.Private);
        await world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == world.BotId, RunWorld.Token);
            bot.SandboxSettings = bot.SandboxSettings with { IdleTimeoutMinutes = 1 };
            return true;
        });
        var broker = world.StartHost().Services.GetRequiredService<SandboxBroker>();
        await broker.WriteFile(Call(world, world.BotId), null, "/home/user/notes.txt", "keep me", RunWorld.Token);
        return (world, broker);
    }

    [Fact]
    public async Task A_running_sandbox_past_its_idle_time_is_paused_when_the_provider_does_not_pause_itself()
    {
        var provider = new FakeSandboxProvider { Capabilities = FakeSandboxProvider.Everything with { PausesOnItsOwn = false } };
        var (world, broker) = await IdleSandbox(provider);
        await using var _ = world;

        var early = await Sweep(world, provider, TimeSpan.FromSeconds(30));
        var late = await Sweep(world, provider, TimeSpan.FromMinutes(5));
        var again = await Sweep(world, provider, TimeSpan.FromMinutes(6));
        var paused = await ReadSandbox(world, world.BotId);
        var read = await broker.ReadFile(Call(world, world.BotId), null, "/home/user/notes.txt", RunWorld.Token);

        early.Should().Be(0, "the idle time is not over");
        late.Should().Be(1);
        again.Should().Be(0, "a paused sandbox is not paused again");
        paused.State.Should().Be(SandboxState.Paused);
        provider.Pauses.Should().ContainSingle().Which.AccessToken.Should().BeEmpty("pausing needs no token, so the sweep never reveals one");
        read.Content.Should().Be("keep me", "its next use wakes it with its files");
    }

    [Fact]
    public async Task A_sandbox_extended_while_the_sweep_looked_is_left_running()
    {
        var provider = new FakeSandboxProvider { Capabilities = FakeSandboxProvider.Everything with { PausesOnItsOwn = false } };
        var (world, _) = await IdleSandbox(provider);
        await using var _ = world;
        provider.BeforePause = async (_, _) => await world.Read(async db =>
        {
            var row = await db.Sandboxes.SingleAsync(sandbox => sandbox.OwnerBotId == world.BotId, RunWorld.Token);
            row.ExpiresAt = DateTimeOffset.UtcNow.AddHours(1);
            return true;
        });

        var changed = await Sweep(world, provider, TimeSpan.FromMinutes(5));

        changed.Should().Be(0);
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Running, "someone kept it alive after the sweep found it");
    }

    [Fact]
    public async Task Nothing_is_paused_for_a_provider_that_pauses_itself()
    {
        var provider = new FakeSandboxProvider();
        var (world, _) = await IdleSandbox(provider);
        await using var _ = world;

        var changed = await Sweep(world, provider, TimeSpan.FromMinutes(5));

        changed.Should().Be(0);
        provider.Pauses.Should().BeEmpty();
        (await ReadSandbox(world, world.BotId)).State.Should().Be(SandboxState.Running);
    }

    #endregion

    #region Sandbox Fixtures

    private async Task<RunWorld> SandboxWorld(FakeSandboxProvider provider) =>
        await RunWorld.Create(
            postgres,
            new ScriptedModel([new TextOutput("Done.")]),
            everyHost: services =>
            {
                services.AddSingleton<ISandboxProvider>(provider);
                services.AddSandboxTools();
            });

    /// <summary>Runs one pass of the sweep as if <paramref name="later"/> had gone by.</summary>
    private static Task<int> Sweep(RunWorld world, FakeSandboxProvider provider, TimeSpan later) =>
        new SandboxSweep(
                world.Hosts[^1].Services.GetRequiredService<RunScopes>(),
                provider,
                world.Hosts[^1].Services.GetRequiredService<SandboxAvailability>(),
                new LaterTime(later),
                world.Hosts[^1].Services.GetRequiredService<ILogger<SandboxSweep>>())
            .Sweep(RunWorld.Token);

    /// <summary>Removes the bot through the engine's own service, as the bot editor does.</summary>
    private static Task<bool> Remove(RunWorld world, Guid botId) =>
        world.Transact(async services =>
        {
            (await services.GetRequiredService<BotService>().Remove(botId, null, AuditActor.Person(world.UserId), RunWorld.Token)).Bot.Should().NotBeNull();
            return true;
        });

    /// <summary>A bot beneath another, with its closure rows and depth, as the tree keeps it.</summary>
    private static Task<Guid> AddChild(RunWorld world, string handle, Guid parentId, SandboxPolicy policy) =>
        world.Read(async db =>
        {
            var parent = await db.Bots.SingleAsync(bot => bot.Id == parentId, RunWorld.Token);
            var above = await db.BotAncestors.Where(row => row.DescendantBotId == parentId).ToListAsync(RunWorld.Token);
            var child = new Bot
            {
                Name = handle,
                Handle = handle,
                ModelConnectionId = world.ConnectionId,
                Model = "scripted",
                ParentBotId = parentId,
                Depth = parent.Depth + 1,
                SandboxPolicy = policy,
                SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off },
            };
            db.Bots.Add(child);
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = child.Id, DescendantBotId = child.Id, Distance = 0 });

            foreach (var row in above)
            {
                db.BotAncestors.Add(new BotAncestor { AncestorBotId = row.AncestorBotId, DescendantBotId = child.Id, Distance = row.Distance + 1 });
            }

            return child.Id;
        });

    /// <summary>Saves the bot with a new sandbox policy, and the screen when given, through the engine's own service, as the editor does.</summary>
    private static Task<BotChange> SetPolicy(
        RunWorld world, Guid botId, SandboxPolicy policy, bool? desktop = null, Func<Task>? beforeCommit = null) =>
        world.Transact(async services =>
        {
            var bot = (await services.GetRequiredService<BotRepository>().FindBot(botId, RunWorld.Token))!;
            var edit = new BotEdit(
                bot.Name,
                bot.Handle,
                bot.Avatar,
                bot.DescriptionForBots,
                bot.Instructions,
                bot.ModelConnectionId,
                bot.Model,
                bot.ModelSettings,
                bot.MemorySettings,
                policy,
                bot.SandboxSettings with { Desktop = desktop ?? bot.SandboxSettings.Desktop },
                [],
                bot.BuildLimits,
                bot.RunLimits);
            var saved = await services.GetRequiredService<BotService>()
                .Update(botId, edit, AuditActor.Person(world.UserId), RunWorld.Token);

            if (beforeCommit is not null)
            {
                await beforeCommit();
            }

            return saved;
        });

    /// <summary>The bots an audit row of this action on this bot names as having had their sandbox retired.</summary>
    private static async Task<List<Guid>> Retired(RunWorld world, string action, Guid botId)
    {
        var entries = await world.Read(db => db.AuditLog.AsNoTracking()
            .Where(entry => entry.Action == action && entry.TargetId == botId)
            .ToListAsync(RunWorld.Token));
        return [.. entries.SelectMany(entry => entry.Data.TryGetProperty("retired_sandbox_owner_ids", out var ids)
            ? ids.EnumerateArray().Select(id => id.GetGuid())
            : [])];
    }

    /// <summary>The bot's newest sandbox row.</summary>
    private static Task<Sandbox> ReadSandbox(RunWorld world, Guid botId) =>
        world.Read(db => db.Sandboxes.AsNoTracking().Where(sandbox => sandbox.OwnerBotId == botId).OrderByDescending(sandbox => sandbox.Id).FirstAsync(RunWorld.Token));

    private static Sandbox NewCreatingRow(Guid id, Guid botId) => new()
    {
        Id = id,
        OwnerBotId = botId,
        Provider = "fake",
        ProviderSandboxId = string.Empty,
        State = SandboxState.Creating,
    };

    private static Task<bool> GiveSandbox(RunWorld world, Guid botId, SandboxPolicy policy) =>
        world.Read(async db =>
        {
            var bot = await db.Bots.SingleAsync(found => found.Id == botId, RunWorld.Token);
            bot.SandboxPolicy = policy;
            bot.SandboxSettings = new SandboxSettings { Network = NetworkAccess.Off };
            return true;
        });

    /// <summary>A bot at the top, with its closure row, as the tree keeps it.</summary>
    private static Task<Guid> AddBot(RunWorld world, string handle, Guid? parentId, SandboxPolicy policy) =>
        world.Read(db =>
        {
            var bot = new Bot
            {
                Name = handle,
                Handle = handle,
                ModelConnectionId = world.ConnectionId,
                Model = "scripted",
                ParentBotId = parentId,
                SandboxPolicy = policy,
            };
            db.Bots.Add(bot);
            db.BotAncestors.Add(new BotAncestor { AncestorBotId = bot.Id, DescendantBotId = bot.Id, Distance = 0 });
            return Task.FromResult(bot.Id);
        });

    private static BuiltinToolCall Call(RunWorld world, Guid botId) =>
        new(
            JsonElement.Parse("{}"),
            botId,
            Guid.CreateVersion7(),
            Guid.CreateVersion7(),
            world.Hosts[^1].Services.GetRequiredService<RunScopes>().For(world.SpaceId, world.UserId),
            _ => Task.CompletedTask,
            () => Task.CompletedTask,
            _ => { });

    /// <summary>A command that says it started and runs until the test says so.</summary>
    private static async IAsyncEnumerable<CommandOutput> RunUntil(TaskCompletionSource started, Task done, [EnumeratorCancellation] CancellationToken cancellationToken)
    {
        yield return new CommandStarted(1);
        started.TrySetResult();
        await done.WaitAsync(cancellationToken);
        yield return new CommandExited(0, null);
    }

    #endregion

    #region Nested Types

    /// <summary>The clock as it will read once <paramref name="later"/> has gone by.</summary>
    private sealed class LaterTime(TimeSpan later) : TimeProvider
    {
        #region Public Methods

        public override DateTimeOffset GetUtcNow() => System.GetUtcNow() + later;

        #endregion
    }

    #endregion
}
