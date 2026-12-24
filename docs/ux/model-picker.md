# Model picker

Issues: #581 (the picker of the shared client), #1277 and #1278 (the picker of the retired .NET client).

Wording follows the [copy guide](copy-guide.md).

## The picker today (#581)

**Its job:** choose a model knowing what it costs, how much it holds and what it can do.

One list of rows (`client/src/ModelList.tsx`) serves every place. The rows, their order and the search are in `client/src/modelChoice.ts`. Prices and sizes are the catalog's, and nothing is worked out from them.

| Place | Rows |
| --- | --- |
| Bot editor, `Model`, and the first bot in setup | The models of the chosen connection. Any other ID can be typed |
| Bot editor, `Screen reader` | `Use this bot’s model`, then the space's models that read images |
| A conversation's settings, `Model` | `{bot}’s own model`, then what the server lets this conversation use |
| Connections, a connection | The same rows to read. A press opens the model |

**Closed**, it is a button under its label with the model's name and the first two facts. **Open**, it is a sheet with the search on top and the rows below. In a conversation and on Connections the list is already open.

A row has the name, the facts and the model's ID. Each fact shows only when it is known, in this order: the price (`USD 2.50 in, USD 10.00 out per million tokens`, or `Price not known`), `Holds 200k tokens`, `Reads images`, `Calls tools`, `Reasons`, `Searches the web`, `Makes images`, `Cannot call tools`, the provider's word for its privacy mode, and `Provider default`. The facts wrap. The chosen row says `Chosen` and is heavier.

The person's favorites come first, then the provider's default, then the rest by name. A model that is no longer offered is last, says `No longer offered`, and can be kept but not newly chosen. Every word of a search must be in the name, the ID or a fact.

| State | Shows |
| --- | --- |
| Loading | `Asking the provider which models it has.` |
| The connection lists nothing | `This connection does not list its models. Type the name it expects.` with the field |
| No match | `No model matches “{words}”.` with `Clear the search` |
| A saved model that is not listed | It is the first row, with `Not in the list of this connection` |
| The server refuses a conversation's choice | Its sentence, and the list again with the model still in use chosen |

`Enter a model ID` stays below the list. It opens a field with `Enter the model ID your provider expects.`

Enter or Space opens the picker, and the search has the focus. Down and Up move through the rows, and Up from the first goes back to the search. Letters typed on a row go on in the search. Enter chooses. Escape closes, and the focus goes back to the button.

## The picker of the retired .NET client

What follows is the earlier design. Its sections, rail, options panel and page of rows are not in the shared client.

**The screen's job:** choose the model and the reasoning effort a bot answers with.

One picker serves two places. In the conversation footer it chooses for this conversation. In the bot editor it chooses the bot's default. Both read the same view model (`ModelPickerViewModel`, `src/Drover.Presentation/ViewModels/ModelPicker/`), which has no drawing of its own. This file is the behavior the views draw. The native views are in `src/Drover.Native/Chat` (`ModelPicker`, `ModelPickerView`, `ModelPickerList`, `ModelPickerRail`, `ModelPickerOptions`, `ModelPickerRowView`) and the search line is `Controls/SearchBox`. They add no rule of their own: what a choice closes, what the highlight does and what a state says all come from the view model.

## What the picker is given

| Input | Footer | Bot editor |
| --- | --- | --- |
| Models | `GET .../threads/{threadId}/models?allConnections=true` | `GET /spaces/{spaceId}/models` |
| Connections the person cannot use yet | The same answer, `Unavailable` | The same answer, `Unavailable` |
| The current choice | The model that answers now, and the conversation's own effort and web search | The bot's model, effort and web search, as drafted |
| The bot's effort and web search | Yes, so the picker can show what following the bot means | No |
| `Use the bot's default` row | Yes | No |
| Recent models | Yes, from the device (five, unchanged) | No |
| `Add a model connection` line | Owners and admins | Owners and admins |

Every option of a model carries the efforts it takes (in the shared order of `ModelEffortLevels`), whether it has built-in web search, its connection's kind name and whether the signed-in person starred it. The server fills them from the model's catalog entry with the admin's changes applied.

## Sections, in one list

The list is one scrolling list. A section is a header followed by its rows. The order is fixed:

1. `Use the bot's default` (footer only). One row, no header.
2. `Favorites`, only when the person has starred a model they may use.
3. `Recent models`, footer only, only while nothing is searched.
4. One section for each connection the person can use, named by the connection's name, A to Z.
5. One section for each connection the person cannot use yet, A to Z, with its header and one line.
6. For an owner or admin, a last line: `Add a model connection`, which opens the model connections screen.

A model can sit in Favorites, in Recent models and in its own connection's section. Row keys keep these apart (`favorite:`, `recent:` and `model:`).

There are four kinds of line and no other: a header, a model, an unavailable connection and the add line. There is no "show more" line and no button for one. The list is read by scrolling alone.

### A model row

A model row shows its name, a small provider label, a star and a checkmark when it is the current model. The provider label is:

- the connection's name in Favorites, in Recent models and in search results;
- inside a connection's own section, the vendor of a routed id (`vendor/model` shows `vendor`), and nothing when the id has no vendor, so a section never repeats its own name on every row.

Rows of a section are ordered by name, then by id.

### An unavailable connection

The section has its header and one line. The line says why, in the sentence the server gives (`Problem`), and has one action:

| The person must | Action |
| --- | --- |
| Sign in to it | `Sign in to {connection}` |
| Anything else | `Manage model connections` |

Both open the model connections screen. The models of such a connection are not rows and the keyboard never stops on its line.

## A page of the list

The list can hold thousands of models, so the view draws a page of it. The view model keeps the whole list and a `ListWindow` says which run of it is on the page: 40 rows at first, 40 more each time the reader comes near either end, and never more than 200 at once. The page grows in both directions, so every model is reachable by scrolling, and a section far down the list is reached at once from the rail. Nothing is cut from the list. A search or a change of favorites builds the list again and opens it on the highlighted row.

## The rail

The rail lists the sections: name, kind, whether it is available and whether it is the one in view. Choosing a section puts its header on the page at once, however far down it is. The view tells the view model which row is first on screen, and that sets the section in view.

## Search

The text filters the list on every keystroke. It ignores case and accents. It is split into words, and every word must match one of: the model's name, its full id, the part of the id after the last `/`, the vendor, the connection's name, or the name of the connection's kind. Words match in any order, so `large sample` finds `Sample large model`.

While there is text, Favorites and Recent models are hidden, so no model is shown twice, and the add line is hidden. A section of an unavailable connection shows only when its name or its kind matches.

## Keyboard

One row is highlighted. The view model moves it by one model (`MoveNext`, `MovePrevious`), to the next or the previous section (`NextSection`, `PreviousSection`), to the first or the last model (`First`, `Last`), and about ten models at a time (`PageDown`, `PageUp`). The keys that call them are in the table below. Moves skip headers, unavailable lines and the add line. A move that reaches the edge of the page extends the page, so the highlight never stops at the edge of a page. Opening the picker puts the highlight on the current model and jumps the page to it, or on the first model when the current one is not listed.

| Key | Where | What it does |
| --- | --- | --- |
| Up, Down | The list | Move the highlight by one model |
| Page up, Page down | The list | Move it about ten models |
| Home, End | The list | Move it to the first or the last model |
| Ctrl+Up, Ctrl+Down | The list | Move it to the previous or the next section |
| Right | A model row | Go in to the options of that model |
| Left | The options | Come back to the model row |
| Enter | A model row, or the search box | Choose the highlighted model |
| A letter, a digit, `-`, `.` or `/` | The list | Goes to the search box, which takes the cursor |
| Down | The search box | Goes to the highlighted row |
| Escape | Anywhere in the picker | Empties the search box when it has text. With no text it closes the picker, and the cursor goes back to the control that opened it |
| Tab | The list | Goes from the highlighted row to its star, then on to the rail and the options |

Only the highlighted row and its star are tab stops, so Tab does not walk a list of thousands. Choosing a row with a press or with Enter does the same, and each group of options is one arrow key group.

## The views

### A wide window

At 640 px and wider the picker is a flyout. In the conversation it opens above the model chip. In the bot editor it opens below the Model trigger. It is at most 720 px wide, never wider than the window less a margin, and as high as the smaller of 520 px and half the window while it holds a list. A message with no list (the models could not be read, or there are none) takes only the room it needs. It has three parts side by side:

- the rail, 48 px wide, one tile for each section;
- the body: the search box over the one list;
- the options panel, 220 px wide, drawn only while the highlighted model has an option.

The sizes are the tokens `DvPickerWidth`, `DvPickerHeight`, `DvPickerRail` and `DvPickerOptions`. The search box has the cursor when the picker opens.

### A phone

Under 640 px the picker is a sheet from below, with its title and the sheet's own `Close` button. It holds, from the top:

- the search box;
- the options strip, one line naming the highlighted model and its choices as small segments that wrap, drawn only while it has an option;
- a row of section chips that scrolls sideways;
- the list, with rows 44 px high.

The search box does not take the cursor on open, so the keyboard of a phone does not cover the list.

### The search box

One line: the search icon inside a framed pill, the placeholder `Search models`, and no visible label. A screen reader reads `Search models`. Every change filters at once, with no wait and no submit. The text is the platform's own input.

### The rail and the chips

One tile for each section, in the order of the list, as a monogram of the connection's name, or a star for Favorites. On a phone the same sections are chips with the section's name. A tile or chip is named `Go to {connection}`, and one that is not available is named `Go to {connection}, not available` and is drawn in the quiet ink. The one whose section is in view is marked. Choosing one puts its header at the top of the list at once, and the page is built around it.

### A model row

Two buttons side by side: the row, which chooses, and the star, which is a toggle. The accessible name of the row is `{model}, {connection}`, and its status is `Current model` and `Favorite` when they apply. The highlighted row has the raised surface. Rows are 32 px high with a pointer and 44 px with touch. The provider label sits after the name when it fits and under it when it does not.

The star is `Star` when the model is not a favorite and `StarFilled` when it is, both drawn in the cut style of the other icons. Its accessible name is `Add {model} to favorites` or `Remove {model} from favorites`, and it reports whether it is pressed.

### The options

For the highlighted model, a heading with its name and, in the panel, its connection's name, then one group for `Reasoning effort` and one for `Built-in web search`, each only when the model has it. A group is named `Reasoning effort for {model}` and `Built-in web search for {model}`. The choice in effect has a check, the raised surface and the label weight, so it never shows by color alone. Arrow keys move inside a group.

### An unavailable connection

Its header, then the sentence the server gave and one action, as a link. For an owner or an admin the last line of the list is `Add a model connection`. A link of the list closes the picker when it is followed.

### Motion

The picker adds no motion. The sheet and the flyout open as the platform opens them, and a jump moves the list with no animation.

## Options for the highlighted model

The panel shows only what the highlighted model supports.

| Option | Shown when | Choices |
| --- | --- | --- |
| Reasoning effort | The model takes an effort | `Model's default`, then only the levels the model takes, lowest first |
| Built-in web search | The model has it | `Off`, `When needed`, `Always` |

A model with neither shows no panel.

The levels are worded as follows. A level a catalog reports that is not in this table is shown as itself, in sentence case.

| Level | Words |
| --- | --- |
| `minimal` | `Minimal` |
| `low` | `Low` |
| `medium` | `Medium` |
| `high` | `High` |
| `xhigh` | `Extra high` |
| `max` | `Max` |
| none (empty) | `Model's default` |

**The checked option.** For the current model it is the current choice. For any other model it is the current effort carried over when that model takes it, else the bot's effort when it takes that, else `Model's default`. Web search follows the same rule, with `Off` as the last fallback.

## What a choice holds

A choice is the whole wanted state, never a patch: the connection, the model, the reasoning effort and the web search, sent together (`ChooseModelRequest`, `ModelPickerChoice`).

| Member | Null | Empty | Any other value |
| --- | --- | --- | --- |
| Model | The bot's own model | | A model of the connection |
| Reasoning effort | Follow the bot | The model's own default, no effort sent | One level |
| Web search | Follow the bot | | `off`, `automatic` or `on` |

Every member null resets the conversation to the bot's default. The server refuses an effort the answering model does not take with `{model} takes these reasoning efforts: low, medium, high.`, and `automatic` or `on` web search on a model without it with `{model} has no built-in web search.` (`off` is always accepted).

A value that is only what following the bot already gives is sent as null, so a conversation that follows the bot keeps following it. A choice the person makes on an option is always sent as chosen. A choice that changes nothing raises nothing. The picker for the old footer (`ComposerViewModel.ChooseModel(ModelOption)`) sends no effort and no web search, as it always did, so a change of model from it is never refused for an effort the new model lacks.

## The closing rule

A choice that leaves nothing more to choose closes the picker.

- Choosing a model with no options closes it.
- Choosing a model with options keeps it open, with that model current and highlighted, so its effort is one more step.
- Choosing an option closes it.
- Choosing `Use the bot's default` closes it.

## Favorites

The star on a row changes it at once. The view model then saves it (`PUT /spaces/{spaceId}/model-favorites`). When saving fails it puts the star back and shows `DroverHand could not save the favorite. Try again.` as an error toast.

A favorite belongs to one person in one space and follows them across devices. There is no limit on how many a person keeps. A favorite whose model a refresh of the catalog removed is kept and not shown.

## The chip

The model name in the footer is the chip. It shows `{model name} · {Level}` when an effort is in effect and the model takes it, and the model name alone otherwise. With the bot's own model and the bot's effort it shows the bot's effort. The name is cut with an ellipsis before the effort ever is. The chip's accessible name is `Model for this conversation: {model}, reasoning effort {Level}`, or `Model for this conversation: {model}` when no effort shows.

The chip opens the picker. A conversation with only one model to choose still opens it when that model takes an effort or web search, and a conversation whose models could not be read opens it on the failed state, where `Try again` reads them again.

## The bot editor

The Model section has one trigger in place of the Connection list, the Model list, the Reasoning effort list and the Web search control. The trigger shows `{model name} · {Level}` and the connection's name after it, and opens the picker below it. Where no model is offered or the models could not be read, it names the bot's model by its ID. A choice puts the connection, the model, the effort and the web search into the draft together (`ModelSectionViewModel.ChooseFromPicker`). The section keeps `Enter a model ID`, which shows the Connection list and the model field again, the hint for a model the connection does not list, the screen reader choice, structured output, temperature, the longest answer and the link to the model connections.

## States

| State | Words | Action |
| --- | --- | --- |
| Loading | `Loading the models.` | None |
| Failed | `DroverHand could not load the models.` | `Try again` |
| No model at all | `No model can answer yet.` | `Manage model connections` |
| Nothing matches the text | `No model matches "{query}".` | `Clear the search` |

In the bot editor a failure to load the models is the picker's alone: the rest of the Model section keeps working.

## Every string

`Use the bot's default`, `Favorites`, `Recent models`, `Add a model connection`, `Sign in to {connection}`, `Manage model connections`, `Model's default`, `Minimal`, `Low`, `Medium`, `High`, `Extra high`, `Max`, `Off`, `When needed`, `Always`, `Loading the models.`, `DroverHand could not load the models.`, `Try again`, `No model can answer yet.`, `No model matches "{query}".`, `Clear the search`, `DroverHand could not save the favorite. Try again.`

## Settings and defaults

This spec adds no setting. Favorites are stored per person per space on the server, not on the device. Recent models stay in the device's settings and keep their limit of five. The conversation's effort and web search are stored with the conversation, and a conversation that has never chosen follows its bot.

## Accessibility

- Each model row's accessible name is `{model}, {connection}`, and its status says `Current model` and `Favorite` when they apply.
- The rail and the chips are named `Go to {connection}`. A group of options is named `Reasoning effort for {model}`.
- The count of a search is announced politely: `12 models match`, or `1 model matches`.
- The keyboard reaches every action, and a screen reader reads the checked option of each group.
- Every target is 32 px or more with a pointer and 44 px with touch.

## Acceptance checks

- [ ] Every sentence in this file appears exactly as written.
- [ ] 2,000 models on five connections are all reached by scrolling, and the page never holds more than 200 rows (`ModelPickerViewModelTests`).
- [ ] The picker draws a page of the view model and never the whole list, and has no show more control (`ModelPickerViewTests`, and `conversation-model-picker-scroll` in the browser check).
- [ ] The Model section of the bot editor has one trigger and no Connection list followed by a Model list (`ModelPickerViewTests`, and `bot-editor-model-picker` in the browser check).
- [ ] The stars are cut-style icons (`ModelPickerViewTests`).
- [ ] The picker works on a wide window and on a phone, in both themes: `conversation-model-picker`, `conversation-model-picker-jump`, `conversation-model-picker-search`, `conversation-model-picker-effort` and `conversation-model-picker-unavailable` in the browser check, each at 1280 and 360.
- [ ] A conversation stored before the options existed follows its bot's effort and web search.
