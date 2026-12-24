# Knowledge pages

Issue: #1299. The server part is described in [02-data-model.md](../architecture/02-data-model.md#knowledge-bases).

Wording follows the [copy guide](copy-guide.md).

**The screen's job:** read what the bots keep about a subject, and correct it.

A bot files Markdown pages by subject, in folders, and links them. The person comes here to read a page, to fix one, to check what came from outside, and to take back a change. So the page itself is the largest thing on the screen, the tree is there to get to it, and everything else is one press away.

## Where it opens from

| From | Opens |
| --- | --- |
| The rail, `Knowledge`, after `Projects`. Below 800 px, the row `Knowledge` in Settings, after `Projects` | The base the person last had open on this device, or the first in the list |
| A bot's page, the row `Knowledge` | That bot's own pages |
| A project, the row `Knowledge base` | The base the project names |
| A link to a page in a reply, and the card of a knowledge tool | That page |

Settings has no row for projects below 800 px, so `Knowledge` is the first row of the space there. In the bot editor the row is in `Memory and initiative`, under the limits of a search.

Address `/knowledge/{base}` for a base and `/knowledge/{base}/{page}` for a page. These are the addresses a bot is given for its links, so a link in a reply opens without a request to find it. Window title `{page title} – DroverHand`, or `Knowledge – DroverHand` with no page open, with the separator of every other screen.

## Layout

```text
360 px, the pages                        360 px, a page
+--------------------------------------+ +--------------------------------------+
| Knowledge                     [ ... ]| | <  Office network             [ ... ]|
| v Atlas                              | | concepts/office-network              |
| |_Search pages______________________|| | From outside, not checked            |
| [ New page ]                         | | [ Approve page ] [ Edit page ]       |
|                                      | |                                      |
| Index                                | | The office has two routers. The      |
| v concepts                           | | first one is in the hall, see        |
|     Office network                   | | Router setup.                        |
|     Router setup                     | |                                      |
| > sources                            | | Linked from                          |
|                                      | |   Index                              |
|                                      | | Source                               |
|                                      | |   Open the conversation              |
+--------------------------------------+ +--------------------------------------+

900 px and wider
+--------------------------------------------------------------------------------------+
| Knowledge   v Atlas        [ New page ]                          [ Show links ] [ ... ]|
|--------------------------+-----------------------------------------------------------|
| |_Search pages_________| | Office network                              [ Edit page ]  |
|                          | concepts/office-network                                    |
| Index                    | Changed by Atlas, 14:02                                    |
| v concepts               | The office has two routers. The first one is in the hall,  |
|     Office network       | see Router setup.                                          |
|     Router setup         |                                                            |
| > sources                | Linked from     Index                                      |
|                          | Source          Open the conversation                      |
+--------------------------+-----------------------------------------------------------+
```

(Atlas and the pages are samples.)

- The tree is 280 px wide and the page takes the rest, with the text at the theme's reading width. Below 800 px of pane the two are separate panes: the tree first, a page over it, and the way back named `Pages`.
- The tree and the page stay mounted while the pane is resized. The open folders, the search and the place in the page are kept.
- A page is drawn the way a reply is: `MarkdownView`, plain text for markup, no picture loaded from another address. It sits on `bg-1` with no card around it.
- The title is the level 1 heading. A page whose text starts with the same heading does not show it twice.
- `Linked from` and `Source` come after the text and are left out when they are empty.

Components: `Select` for the base, a search `Field`, `Button` `New page` (`Quiet`), `Button` `Show links` (`Quiet`), `Menu`, a tree, and on a page `Button` `Edit page` (`Quiet`) and `Approve page` (`Primary`, only on a page that waits for it).

### The base choice

The `Select` is labeled `Knowledge base`. A bot's own base reads the bot's name. A shared one reads its own name. Shared ones come first, then the bots, each by the alphabet. After a base with pages nobody has checked: `{n} not checked`. A bot with no pages yet is in the list too; choosing it opens the empty state. The base of a bot that was removed comes last and reads `Pages of a removed bot`.

Owners and admins have a last item, `New shared knowledge base`.

### The tree

- Folders and pages in one tree, folders first, each by the alphabet, except that a page at `index` stands first and is open when the screen opens with no page named.
- A page is a row with its title. Its path is the second line only when two pages in the folder have the same title. A page nobody has checked has the words `Not checked` after its title, in `warn`.
- A folder is a disclosure. Folders are closed at first, except the ones above the open page. More than 200 rows are drawn as they scroll into view.

### The menu

In this order. An action the person may not use is left out.

| Item | Who |
| --- | --- |
| `History` | everyone |
| `Import pages` | everyone |
| `Save a copy` | everyone |
| `Show links` (below 900 px, where it has no button) | everyone |
| `Bots and name` | owners and admins |
| `Remove knowledge base` (danger, after a line) | owners and admins |

On a page the menu holds `Copy link`, `History of this page`, and `Remove page` (danger, after a line).

## Search

The field is labeled `Search pages`. It looks in this base only, 300 ms after the last key, and every word must match; the last word may be the start of a longer one. The result takes the place of the tree: the title, the path in `text-3`, and two lines of the text with the words that matched in label weight. Escape clears the field and the tree is back as it was.

## Reading a page

- A link to another page of the base opens it here. The way back is the browser's and the device's own.
- A link to a page that does not exist is drawn in `text-3` with a dotted line. Its accessible name ends with `, no page yet`. A press opens the form for a new page at that path.
- A link to another address is drawn as in a reply: its words, then the address as text. It is not opened.
- `Source` reads `Open the conversation` for a message the person may read, and the file's name for a file. When neither may be read by this person the row is left out. It never says that something is hidden.
- Two lines under the title: `{path}`, then `Changed by {name}, {time}`. The name comes from the newest line of the page's history. The person who is reading reads `you`. The client has no list of the people of a space, so every other person reads `another person`. A person who is gone reads `someone who is no longer here`, and a bot that is gone reads `a removed bot`.

### A page from outside

A page that a bot wrote after it read something from outside, and every imported page, is marked until a person has looked at it. Under the title:

| Part | Words |
| --- | --- |
| `Badge` (`Warn`) | `Not checked` |
| Line | `This page came from outside. Read it before a bot relies on it.` |
| Button | `Approve page` |
| After it | toast (`Success`): `Page approved.` with the action `Undo` |

Saving an edit approves the page too, and the form says so above its buttons: `Saving also marks the page as checked.`

## What happened

Where this page says toast, the message is a strip at the bottom of the screen. It stays until it is closed, another message takes its place, or a form is opened, so `Undo` never runs away from a person who reads slowly or uses a screen reader.

## Editing

`Edit page` turns the page into a form in the same place. On a phone the form is the whole pane.

| Field | Hint |
| --- | --- |
| `Title` | none |
| `Path` | `Folder and name, such as concepts/network. Links to this page follow when you change it.` |
| `Text` | `Markdown. Link to a page as [Title](folder/name.md).` |

- `Text` is a `TextArea` in the machine face, at least 12 lines, growing with the text. It has one helper, `Add a link`, which opens a list of the pages with a search field and writes the link at the cursor.
- With a limit on the length, a count appears from 80 percent of it: `{n} of {max} characters`. At the limit the text can still be entered, and `Save page` is refused with the server's sentence.
- Buttons `Save page` (`Primary`) and `Cancel` (`Quiet`). Leaving with changes asks: title `Leave without saving?`, buttons `Keep editing` and `Discard changes` (`Danger`).
- `New page` is the same form, empty, with the path of the open folder filled in. Its button reads `Create page`.

| State | Words |
| --- | --- |
| Saving | the button reads `Saving` and is disabled |
| Saved | toast (`Success`): `Page saved.` with the action `Undo` |
| Refused | the server's sentence under the field it is about: the path, the title or the text |
| Someone else saved first | `StatusNote` (`Danger`) above the buttons: `This page has changed since you opened it.` and the buttons `Show the new page` and `Keep my text`. `Show the new page` puts the saved page above the form, for reading. `Keep my text` makes the next save replace it. The person's words are never thrown away |
| The page was removed meanwhile | `This page was removed. Create it again to keep your text.` and the button reads `Create page` |
| Removed | toast (`Success`): `Page removed.` with the action `Undo`. No question is asked first, because Undo brings back exactly the same page |

## History and Undo

`History` opens a `Sheet` with the lines of the base, newest first. `History of this page` opens the same sheet with that page's lines. Fifty at a time, with `Show earlier changes`.

| Kind | Sentence |
| --- | --- |
| `created` | `{name} created {title}` |
| `changed` | `{name} changed {title}` |
| `relinked` | `{name} moved a page that {title} links to` |
| `merged` | `{name} merged {title} into another page`, and with the links it moved `{name} merged {title} into another page and changed {n} more pages` |
| `removed` | `{name} removed {title}` |
| `approved` | `{name} approved {title}` |
| `imported` | `{name} imported {title}` |
| `undone` | `{name} undid a change to {title}` |

- A bot that worked for the person reads `{bot}`, and the row has the link `Open the conversation` when the person may read it.
- A row opens to show the page before and after, each as text in the machine face, with the lines that differ on `bg-2`, a word before each group (`Before`, `After`), and never by color alone. A change that made the page says `There was no page before.` One that removed it says `There is no page after.`
- Lines made by one operation, such as a merge and the links it moved, are one row: `{sentence of the first line} and {n} more pages`. It opens to all of them.
- Every row has `Undo`. It asks nothing, and the undo is a line of its own that can be undone.

| State | Words |
| --- | --- |
| Loading | `Loading the history.` |
| Nothing yet | `No page has been changed yet.` |
| Failed | `DroverHand could not load the history`, `{failure sentence}`, `Try again` |
| Undone | toast (`Success`): `Change undone.` with the action `Undo`, which takes the undo back |
| Refused | toast (`Error`) with the server's sentence: `There is nothing to undo. The page is already as it was before.` or `Another page is at the old path now. Move that page first, then undo.` |
| No earlier changes | the button is removed. One line in `text-3`: `That is the start of the history.` |

A page that changed again since the same operation is left as it is by an undo of another page. After such an undo the toast reads `Change undone. Pages that changed since are left as they are.`

## The links between pages

`Show links` puts a drawing of the base in place of the page. The question it answers is which pages belong together and which stand alone. It is never drawn in a conversation.

- A page is a dot with its title. A link is a line with a small arrow at the page it leads to. A link with no page at its end is a hollow dot with its path in `text-3`. Page dots are `text-2`, lines the stronger `edge`, because `line` cannot be seen against the page, and the open page `ember`. Nothing glows and nothing moves by itself: the places are worked out before the first drawing and stay.
- The size of a dot is the same for every page. The number of links is not a score.
- Hover, focus or a tap on a dot draws its lines in `text` and the rest in `line`. A press shows a panel: the title, `Links to {n} pages`, `Linked from {n} pages`, and the button `Open page`. A second press opens the page. Hover and focus alone show no panel, so the drawing does not change its size while a person moves over it.
- Pinch, the wheel, and the buttons `Zoom in`, `Zoom out` and `Fit` change the size. Dragging moves it. Titles that would cover each other are left out until there is room.
- With more than 300 pages the drawing starts at the open page and shows the pages at most two links away, with the line `Showing the pages near {title}.` and the button `Show all {n} pages`.
- `Show as a list` is always there, and is the way it opens below 560 px of pane: every page with `Links to` and `Linked from` under it, each a link. The drawing and the list hold the same links: both come from one request.
- The button reads `Show pages` while the links are shown, and Escape goes back.

| State | Words |
| --- | --- |
| Loading | `Loading the links.` |
| No links | `No page links to another yet.` and the pages as dots |
| Failed | `DroverHand could not load the links`, `{failure sentence}`, `Try again` |

## Import and export

`Save a copy` saves `{base name}.zip`: a folder of Markdown files whose links work in any program that opens one. While it is made the item reads `Saving a copy`. Then toast (`Success`): `Saved {n} pages.` or (`Error`): `The copy could not be saved. {failure sentence}`

`Import pages` opens a `Sheet`:

1. **Choose.** `Choose a .zip archive or a folder of Markdown files.` with `Choose archive` and `Choose folder`. A device that cannot choose a folder reads `Choose a .zip archive of Markdown files.` and has only `Choose archive`. One line: `Nothing is kept until you have looked at it.`
2. **Review.** One row for each page: the title, the path, and `New`, `Replaces a page` or `No change`. A row opens to show the start of its text as plain text, with `The rest is not shown here.` when it was cut. A page that cannot be kept has the server's sentence in `danger` and is not counted. `{n} other files are left out.` stands under the list. When pages would be replaced, a `Switch`: `Replace {n} pages that are here already`, off.
3. **Keep.** `Import {n} pages` (`Primary`) and `Cancel`.

| State | Words |
| --- | --- |
| Reading | `Reading the files.` |
| Cannot be read | the server's sentence, and `Choose archive` again |
| Too large | `This import is larger than this server takes at once.` |
| Nothing to import | `There is no Markdown file in this import.` |
| Everything is here already | `Every page of this import is here already.` and only `Close` |
| Changed since the review | `This import is not what you reviewed. Review it again.` and `Review again` |
| Kept | toast (`Success`): `Imported {n} pages. They are marked as not checked.` with the action `Undo` |

## Shared knowledge bases

`New shared knowledge base` and `Bots and name` open a `Dialog` for owners and admins.

- `Name` (`Field`, at most 100 characters). A bot's own base has no name field; the dialog's title is `Bots that use {bot}'s pages`, or `Bots that use these pages` when the bot was removed.
- `Bots`: every bot of the space with a `Select`: `No access`, `Can read`, `Can read and write`. The bot whose own base it is reads `Can read and write` and cannot be changed.
- One line: `Everyone in this space can read and change the pages.`
- Buttons `Create knowledge base` or `Save changes`, and `Cancel`.

`Remove knowledge base` asks: title `Remove {name}?`, text `{n} pages and their history are removed. This cannot be undone. Save a copy first to keep them.`, buttons `Keep it` and `Remove` (`Danger`).

A project's settings have a `Select` `Knowledge base` with `None` first. Hint: `Bots that can use it see its pages first in this project.` When none of the project's bots may read the base: `StatusNote` (`Info`): `No bot of this project can read it. Choose its bots in Knowledge.`

## In a conversation

The live card of a knowledge tool is the ordinary tool line, with these words:

| Tool | Words |
| --- | --- |
| `knowledge.search` | `Found {n} pages for "{query}"`, or `No page found for "{query}"`. Opens to the titles, each a link |
| `knowledge.read` | `Read {title}`, a link |
| `knowledge.write` | `Created {title}` or `Changed {title}`, a link, with the action `Undo` |
| `knowledge.link` | `Linked {title}`, a link, with the action `Undo` |

`Undo` is there while the card has a change to undo, and reads `Undone` after it. A tool that failed keeps the ordinary tool line and its failure.

## States of the screen

| State | Words |
| --- | --- |
| Loading the bases | `Loading knowledge.` |
| Loading a page | `Loading the page.` in the place of the page; the tree stays |
| No base and no bot | `EmptyState`: title `No knowledge yet`, cause `A bot keeps pages here about subjects it works on. Create a bot first.`, action `Create a bot` |
| A base with no pages | `EmptyState`: title `No page yet`, cause `Ask {bot} in a conversation to keep something, or write the first page.`, action `New page`. For a shared base `{bot}` reads `a bot`. A bot that kept nothing gets its base with the first page or the first import, never by being looked at |
| Search found nothing | `No page matches these words.` with the action `Clear the search` |
| No page chosen, and none at `index` | `Choose a page.` in `text-3`, in the place of the page |
| The page is gone | `EmptyState`: title `This page is not here`, cause `It was removed or merged into another page.`, action `Show the history` |
| The base is gone, or is in another space | `EmptyState`: title `This knowledge base is not here`, cause `It was removed, or you are in another space.`, action `Show all knowledge` |
| Failed | `EmptyState`: title `DroverHand could not load the pages`, cause `{failure sentence}`, action `Try again` |
| Offline | what is on the screen stays readable. `Save page` shows its failure note and keeps the text |
| Full | the server's sentence where the person tried to add a page: `This space has {n} knowledge pages, and it may have {max}. Merge or remove a page first.` |

## Light and dark

Tokens only: `bg-1` behind the page and the tree, `line` between them, `text` for the words, `text-2` for the tree, `text-3` for paths and times, `warn` for `Not checked`, `danger` for a refusal, `ember` for the open page and the one primary action. Screenshots of each state, dark and light, at 360 px and 1280 px.

## Keyboard and accessible names

- The page has one level 1 heading: the page's title, or `Knowledge` when none is open. Headings in the page's text start at level 2.
- Regions: `Pages` for the tree (navigation), `{title}` for the page (main), `Links between pages` for the drawing.
- The tree is one stop for Tab. Up and Down go to the next and the previous row, Right opens a folder and Left closes it or goes to the folder it is in, Home and End go to the first and the last, a letter goes to the next row that starts with it, Enter opens a page. A row's name is its title, then `not checked` where it applies; a folder's is its name and `{n} pages`.
- Focus order from 800 px: the base choice, `New page`, `Show links`, the menu, the search, the tree, the page's actions, the page. Below it: the menu, which stands beside the heading, the base choice, the search, `New page`, the tree.
- Opening a page from the tree moves the focus to its heading below 800 px and leaves it in the tree above. A page that arrives is announced politely by its title.
- In the drawing, Tab goes from dot to dot in the order of the tree, Enter opens the panel, a second Enter opens the page. A dot's name is `{title}, links to {n}, linked from {n}`. The lines are not announced; the list view says them in words.
- In the form, Ctrl or Command with Enter saves. Escape asks before it throws text away, and closes the form when nothing was changed.
- After `Undo`, `Approve page` or `Remove page` the focus goes to the page's heading, or to the next row of the tree when the page is gone. The toast is announced politely.
- Search results are a list. A polite live region says `{n} pages found.` or `No page matches these words.`

## New pieces

- **`Tree`**: rows with a level, an open state for folders, one selected row. Properties: the rows, the open folders, the selected id, `onOpen`, `onSelect`. The keys above belong to it.
- **`LinkDrawing`**: the dots and the lines from one list of pages and one of links. Drawn with ordinary views, because the client has no package for vector shapes; the places are worked out in the client.

## Settings and defaults

This spec adds no optional element. The base last opened, the open folders and whether the links are shown as a list are kept on the device.

## Acceptance checks

- [ ] A page opens from the tree, from a search result, from a link in another page, from the drawing, and from a link in a reply, each at the same address.
- [ ] Saving, removing, approving, merging by a bot and importing can each be undone from the toast or the history, and the page is then as it was.
- [ ] Two people edit one page: the second is told, and loses no words.
- [ ] The drawing and its list hold the same links as the pages.
- [ ] A page that holds markup, a script or an outside picture is drawn as plain text and loads nothing.
- [ ] A person who may not read the source conversation sees no `Source` row, and no hint that there is one.
- [ ] A member has no `Bots and name` and no `Remove knowledge base`. The server refuses both for them.
- [ ] Every action works with the keyboard alone, the drawing included.
- [ ] The screen fits at 360 px with a 200 character title and a path of eight folders, and passes the shared screen checks, dark and light.
