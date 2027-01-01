# Translated twins: English, Turkish, Greek

**Wish of the operator, 2026-12-29.** Write in English or Turkish, publish in English, Turkish and Greek. The operator reads English and
Turkish, not Greek, and accepts that risk, perhaps with a notice under the post.

## The idea

```
 English ──▶ Greek ──▶ Turkish
    └───────── compare ───────┘      the operator reads both ends
```

The operator never judges the Greek. They judge the differences between the English original and the Turkish that came back. From a
Turkish original it runs the other way: Turkish, Greek, English.

## Is it sound?

**Yes, as a filter for wrong meaning. No, as proof of good Greek.**

| It finds | It cannot find |
|---|---|
| lost or added facts, a turned *not*, wrong numbers or names, wrong sense of a word | stiff or odd Greek, a wrong tone, the wrong form of *you* |

Two weaknesses, and what helps:

- **The way back can hide an error.** A strong model repairs bad Greek without a word. So the second model is a different one, sees only
  the Greek, and is told to translate literally and mark what is odd.
- **The way back can make an error.** Then the Greek was right. So a second Greek translation is made separately: when both agree,
  the fault is probably in the way back.

Research agrees on the limits: a 2026 [benchmark](https://arxiv.org/pdf/2608.03803) names the mixing of both directions' errors as a weakness. A 2026
[study](https://arxiv.org/pdf/2609.14963) without human references found about two thirds of the serious errors by looking at the fifth of the texts that
seemed worst. That was another pair of languages. Nothing was found for Greek and Turkish, so **we would measure it ourselves**.

## The decision table

Sentence by sentence. Code checks first: numbers, names, links, handles, hashtags and length must be the same. Then the comparison:

| English | Came back in Turkish | Finding | Choices |
|---|---|---|---|
| We cut costs by a third. | Maliyetleri üçte bir azalttık. | same | - |
| You may cancel any time. | İptal etmelisiniz. | **changed: "may" became "must"** | translate again · make the English simpler · leave the sentence out · fine as it is |

Only rows with a finding need an answer. A sentence that fails twice is usually an idiom: a simpler original is the cure.

## Rules

- A translation is a draft like any other: it posts only after approval. For Greek, approval means "I accept the comparison", and
  the record says so.
- The notice, when switched on: "Translated by machine" in Greek, plus a link to the original where there is room.
- Never automatic approval for a language the operator does not read.
- A fixed list of words: names, brands, terms that stay English, the polite or friendly *you*.
- No legal, medical or money statements in Greek without a reader of Greek.
- The post tells the network its language, as it does for English and Turkish.

## Before building

1. **AI policy.** `AGENTS.md` allows rewriting, not translation. It needs the operator's change.
2. **AI on the server** is off today.
3. **A trial, by hand:** 20 real posts through the steps, then read once by someone who knows Greek. How many errors did the table miss?
   If more than one post in twenty was wrong and unmarked, the notice is not enough.

Order: English and Turkish twins first, where the operator can judge both. Greek afterwards, on the same screen.
