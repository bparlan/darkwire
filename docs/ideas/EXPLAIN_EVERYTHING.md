# Explain everything

**Wish of the operator, 2026-12-29.** Darkwire should feel finished before friends use it: nobody should wonder what a button does.

## The idea

- **One large bar** at the bottom of the main panel. It always shows the current state. Point at a button and it says what that button
  does. The text is big enough to read from a distance.
- **Explanations move out of the pages** behind a small **?**. Pointing at it shows the text in the same bar.

The bar exists already in a small form: the activity bar (`#activity-bar`) shows *Ready* and what runs in the background.

## How it could work

- **All texts in one file**, one short sentence per control: what happens, and whether it can be undone. "Approves this text. It may
  go out from now on. You can undo it."
- **Not only the mouse.** The same text appears when a control is reached with the Tab key and is read out by a screen reader
  (`aria-describedby`). On a phone, tapping **?** shows it.
- **State first.** An error or a running job is never hidden by an explanation: the bar has a fixed place for each.
- **No jumping.** The bar keeps its height, two lines at most.
- **A test** opens every page and fails when a button has no explanation. So it stays complete.
- Warnings and what is needed for a decision stay on the page. Only background moves behind **?**.

## Size

Three slices: the bar with Today and Review; the other pages; moving page texts behind **?**.
The first alone shows whether it helps.

## Then the rest of the polish

Watch two people use it without help and write down every stop. That list, not taste, decides what comes next.
