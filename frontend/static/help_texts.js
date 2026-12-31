// frontend/static/help_texts.js
//
// What each control does, one short sentence or two: what happens, and whether
// it can be undone. A control names its text with `data-help` (its own, or the
// nearest one around it). The browser test `test_help_bar.py` fails when a
// control on an explained page has no text here.

export const HELP = {
    // The frame around every page
    'frame.skip': 'Jumps over the menu to the page itself.',
    'frame.menu': 'Shows or hides the menu.',
    'frame.new': 'Opens a box for a new idea: write or paste a text. You can also keep it as a private note.',
    'frame.find': 'Finds a page, a campaign or a command by its name.',
    'frame.chat': 'Asks the AI about your queue and numbers. It can propose a change; nothing happens until you confirm it.',
    'frame.credit': 'Opens the website of the person who makes ownwire.',
    'frame.undo': 'Takes the last action back.',
    'frame.undo-close': 'Closes this note. What you did stays done.',
    'frame.undo-close': 'Closes this note. What you did stays done.',
    'frame.clear-halt': 'Lets the scheduler post again. First look at what stopped it.',
    'menu.today': 'What needs you, what goes out next, and what was posted.',
    'menu.library': 'Everything you wrote: ideas, notes, articles and drafts.',
    'menu.calendar': 'When posts go out, and what happened before.',
    'menu.inbox': 'Replies, mentions and quotes from your platforms.',
    'menu.setup': 'Your platforms, categories and settings.',
    'tab.today': 'What needs you now, the next posts, and the posts of the last 24 hours.',
    'tab.review': 'Texts that wait for your yes or no, one idea at a time.',
    'tab.suggestions': 'What ownwire noticed in your own posts. Nothing changes until you accept a suggestion.',

    // The left panel
    'panel.mode': 'Says whether posts go out by themselves. Opens Today, where you change it.',
    'panel.needs': 'Something waits for you. Opens the page where you settle it.',
    'panel.platform': 'The number is today\'s posts and the most a day may have. Opens this platform\'s settings.',
    'panel.reply': 'Somebody answered you. Opens the message in the Inbox.',

    // Today
    'mode.off': 'Stops automatic posting. Approved texts wait; nothing is lost.',
    'mode.dry': 'Practises: chooses what would go out and writes it down, but posts nothing.',
    'mode.live': 'Lets approved texts go out by themselves in your posting windows. Asks you first.',
    'today.need': 'Opens the page where you settle this.',
    'today.pause': 'Holds this post back. It stays approved, the others move up, and you can undo it.',
    'today.post': 'Opens the post on its platform in a new tab.',
    'question.answer': 'Write as you would speak. Your answer becomes a private note; no AI reads it.',
    'question.keep': 'Keeps your answer as a private note. You can undo it.',
    'question.later': 'Puts the question off for now. You can undo it.',
    'question.skip': 'Closes this question without an answer. You can undo it.',
    'question.enough': 'Stops here. Your first answer is already kept.',
    'question.idea': 'Starts an idea from this note. You see it before it is saved.',
    'question.note': 'Opens the note in the Library.',
    'question.close': 'Closes this box. The note stays.',

    // Review
    'review.refresh': 'Reads the waiting texts again.',
    'review.open': 'Opens the idea with its text, platforms and all its drafts.',
    'review.own': 'Shows the text you wrote yourself, before it was shaped for each platform.',
    'review.shared': 'The AI writes at most one short and one long text in place of these drafts. You can undo it.',
    'review.card': 'One text to decide on. It is approved with the next step unless you drop it.',
    'review.platform': 'Shows the exact post for this platform.',
    'review.approve': 'Approves this text although a check has a complaint. It counts with the next step.',
    'review.drop': 'Marks this text as not wanted. It counts with the next step, which you can undo.',
    'review.keep': 'Takes this text back in. It counts with the next step.',
    'review.old': 'Chooses between the text posted before and the new one. It counts with the next step.',
    'review.edit': 'Opens the text so you can change it yourself. The earlier version is kept.',
    'review.new': 'Asks the AI for another version. You can say what should change. The earlier version is kept.',
    'review.wish': 'Say what should be different, for example: shorter. Empty means only other words.',
    'review.write': 'Sends your wish to the AI. The new text still needs your approval.',
    'review.text': 'Change the text here. Ctrl or Cmd and Enter saves it.',
    'review.save': 'Saves your text as a new version. It still needs your approval.',
    'review.cancel': 'Closes this without saving.',
    'review.details': 'Shows the checks and the older versions.',
    'review.add': 'Adds this platform to the idea and writes a text for it. Nothing is posted before you approve it.',
    'review.missing': 'Writes the texts that are still missing. Nothing is posted before you approve them.',
    'review.alt': 'Describes the picture for people who cannot see it. A picture is not posted without it.',
    'review.step': 'Does what the button says for this idea and goes to the next one. Approved texts may go out from then on. z undoes it.',
    'review.back': 'Shows the idea before this one. Nothing is decided.',
    'review.skip': 'Goes to the next idea. This one keeps waiting.',
    'review.undo': 'Takes the last step back, as long as the text has not been posted.',
    'review.rest': 'Shows the ideas that still have texts to decide.',
    'review.scope': 'Approves every waiting text of this kind that passed all checks.',
    'review.auto': 'Lets ownwire approve texts of this kind by itself, or stops it. Each one still waits some hours, so you can say no.',
    'review.veto': 'Stops this text before it can go out.',
    'review.now': 'Approves this text at once, without the waiting time.',
};
