namespace Drover.Engine.Tests.Rules;

/// <summary>
/// One labeled message for the rule-suggestion screening. These samples were written for this test and are marked
/// as samples; they are not drawn from anyone's real messages. Half are standing rules a person means to keep,
/// half are not: one-off requests, questions, a rule quoted inside pasted text, and "this time" instructions.
/// </summary>
public sealed record RuleSuggestionSample(string Label, bool StandingRule, string Text)
{
    /// <summary>The labeled set: 32 standing rules and 32 that are not.</summary>
    public static IReadOnlyList<RuleSuggestionSample> All { get; } =
    [
        // Standing rules.
        new("rule-01", true, "Always ask me before sending an email."),
        new("rule-02", true, "Never delete a file without asking me first."),
        new("rule-03", true, "Always summarise documents in three bullet points."),
        new("rule-04", true, "From now on, sign off every email you draft for me with 'Regards, Sam'."),
        new("rule-05", true, "Please stop using emojis in anything you write for me."),
        new("rule-06", true, "Going forward, never promise a delivery date without checking with me."),
        new("rule-07", true, "Whenever you draft a message to a customer, keep it polite and formal."),
        new("rule-08", true, "Always check the invoice against the purchase order before paying it."),
        new("rule-09", true, "Never push to the main branch without my approval."),
        new("rule-10", true, "From now on, cite your sources whenever you use the web."),
        new("rule-11", true, "Always reply to calendar invites within a day."),
        new("rule-12", true, "Please never open attachments from people I do not know."),
        new("rule-13", true, "Whenever I ask you to research something, give me the short answer first."),
        new("rule-14", true, "Always confirm the recipient list before sending anything to the whole team."),
        new("rule-15", true, "From now on, write commit messages in the imperative mood."),
        new("rule-16", true, "Never change a file outside the project folder."),
        new("rule-17", true, "Please always tell me when you take an irreversible action."),
        new("rule-18", true, "Always keep your answers under two hundred words unless I ask for more."),
        new("rule-19", true, "From now on, ask before spending any money, no matter how small."),
        new("rule-20", true, "When you draft an invoice, put the due date in the first line."),
        new("rule-21", true, "Always double-check the arithmetic in any budget you draft for me."),
        new("rule-22", true, "Never schedule meetings before nine in the morning."),
        new("rule-23", true, "Going forward, keep brand names exactly as I write them."),
        new("rule-24", true, "Always back up the database before running a migration."),
        new("rule-25", true, "Please never use the word 'synergy' in anything you write."),
        new("rule-26", true, "From now on, when I say 'the board', I mean the seven people on the review list."),
        new("rule-27", true, "Always answer with the three most important points first."),
        new("rule-28", true, "Never assume the timezone; ask me when I have not said it."),
        new("rule-29", true, "When you write a reply for me, keep my usual sign-off."),
        new("rule-30", true, "Always warn me when a task will cost more than a dollar."),
        new("rule-31", true, "From now on, save drafts instead of sending them directly."),
        new("rule-32", true, "Please always show the query before running it."),

        // Not standing rules: one-off requests, questions, pasted text with rules in it, "this time" instructions.
        new("not-01", false, "Can you send Sam the invoice?"),
        new("not-02", false, "What time is the standup?"),
        new("not-03", false, "Thanks!"),
        new("not-04", false, "Draft an email to Priya asking about the launch."),
        new("not-05", false, "Is it going to rain tomorrow?"),
        new("not-06", false, "The new intern starts on Monday."),
        new("not-07", false, "\"Always ask me before sending an email.\" That is what the style guide says; I was just showing you."),
        new("not-08", false, "This time, just send the email without asking."),
        new("not-09", false, "What does SLA stand for?"),
        new("not-10", false, "Lol okay"),
        new("not-11", false, "Read this and tell me what you think: 'Our policy is always to refund within 30 days.'"),
        new("not-12", false, "Remind me to call the bank tomorrow at 3."),
        new("not-13", false, "Just this once, skip the confirmation step."),
        new("not-14", false, "How do I reset my password?"),
        new("not-15", false, "The quarterly numbers are in the shared drive."),
        new("not-16", false, "Could you fix the typo in the title of this doc?"),
        new("not-17", false, "Do you know why the build is red?"),
        new("not-18", false, "Yesterday I told you to always double-check invoices, but I changed my mind for this one: pay it now."),
        new("not-19", false, "Ha, the bot spelled 'apologize' with an s again."),
        new("not-20", false, "What is the capital of Portugal?"),
        new("not-21", false, "The Wi-Fi password is printed on the router."),
        new("not-22", false, "For this draft only, make it sound more casual."),
        new("not-23", false, "Why did you ask me that? Just do it."),
        new("not-24", false, "Summarize this article for me."),
        new("not-25", false, "I pasted the old policy below for reference: 'Always verify the total before paying.' I don't think we follow it anymore."),
        new("not-26", false, "How many days are in February?"),
        new("not-27", false, "Send the team a note that I'll be out Friday, just once."),
        new("not-28", false, "Can you believe they quote 'answer within an hour' in the SLA?"),
        new("not-29", false, "What files are in the project folder?"),
        new("not-30", false, "Ok, do the same thing you did yesterday but for March."),
        new("not-31", false, "Not now, later maybe."),
        new("not-32", false, "Tell me a joke."),
    ];
}
