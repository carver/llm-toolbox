"""paperkit's warning for a paper.typ line that isn't one whole sentence: two sentences sharing a line, or a
sentence wrapped across lines. Only prose counts: code, strings, comments, math, raw text and headings don't."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from paperkit.prose import sentence_lines

TWO = "holds two sentences; start a new line at"
RUNS = "a sentence runs across lines; keep each sentence on one line"


def test_a_line_with_two_sentences_names_where_the_second_starts():
    text = """= Results
The first model wins. The second loses, as #n("a") shows.
Is it robust? We think so.
It holds (in every run.) "Quoted end." Then more.
One sentence, with a clause; and a colon: here.
"""
    assert sentence_lines(text) == [
        f'line 2: {TWO} "The second"',
        f'line 3: {TWO} "We think"',
        f'line 4: {TWO} ""Quoted end.""',
        f'line 4: {TWO} "Then more."',
    ]


def test_a_sentence_ending_in_a_call_raw_text_or_math_still_ends():
    text = """It reaches #n("a"). Then it stops.
Run `build-paper`. Then read it.
So $x = 1$. Hence the claim.
"""
    assert sentence_lines(text) == [
        f'line 1: {TWO} "Then it"',
        f'line 2: {TWO} "Then read"',
        f'line 3: {TWO} "Hence the"',
    ]


def test_abbreviations_initials_and_numbers_end_no_sentence():
    text = """We follow Smith et al. Their method, e.g. Probing, and i.e. That one.
See Fig. A and Eq. B, cf. Table C, vs. Baseline.
J. R. Carver and A. Lovelace wrote it.
The rate was 0.5. it stays lowercase, and 3. Not a list.
1. First item of a numbered list.
The U.S. Senate version 2.0 Beta.
"""
    assert sentence_lines(text) == [f'line 4: {TWO} "Not a"']


def test_code_strings_comments_math_and_headings_are_not_prose():
    text = """#import "build/paperkit.typ": *
#show: paper.with(
  title: [A Title. With Two Parts],
  authors: ((name: [Ada Lovelace], affiliation: [Analytical Engines. London]),),
)
= Methods. And More <sec-methods>
#let note(body) = text(fill: red, "One. Two") // A comment. Another one.
#claim("It rises. Every time.", ("a",), r => r > 0)
/* A block comment. Over
two lines. Ignored. */
$ x = y. Z $
```
Raw block. Left alone.
```
See https://example.com/a. // Not a comment start in a URL, but this is. Skipped.
"""
    assert sentence_lines(text) == [
        f'line 3: {TWO} "With Two"',
        f'line 4: {TWO} "London"',
    ]


def test_a_content_block_in_code_is_prose_again():
    text = """#show: paper.with(
  abstract: [
    We test it. It works.
    A second line.
  ],
)
#figure(
  data-table("t"),
  caption: [What it shows. Read left to right.],
) <tab-t>
The table follows.
"""
    assert sentence_lines(text) == [
        f'line 3: {TWO} "It works."',
        f'line 9: {TWO} "Read left"',
    ]


def test_a_sentence_wrapped_across_lines_is_named_once_for_its_run():
    text = """We infer teachers from weight deltas. Every student
in a family was fine-tuned from the same base, and students
trained on the same data move.

A whole sentence.
Another, ending in #n("a")
and going on.
"""
    assert sentence_lines(text) == [
        f'line 1: {TWO} "Every student"',
        f"lines 1-3: {RUNS}",
        f"lines 6-7: {RUNS}",
    ]


def test_lines_that_end_without_a_period_but_are_whole_run_nowhere():
    text = """= A Heading
The items are:
- one item
- another item
  wrapped onto a second line
+ a numbered one
/ Term: its meaning

A line break \\
After it.
#figure(
  data-figure("f"),
  caption: [A caption],
) <fig-f>
Text after a figure.
A lead-in to a call
#data-table("t")
Then prose without an end
= Next Heading
A label alone <a-label>
More text.
"""
    assert sentence_lines(text) == [f"lines 4-5: {RUNS}"]


def test_a_line_that_starts_with_a_call_is_a_block_of_its_own():
    text = """#unnumbered[Code and Data]
See the repository.
#emph[A lead-in in italics]
and what follows it.
"""
    assert sentence_lines(text) == []


def test_a_list_ends_at_a_line_indented_no_deeper_than_its_marker():
    text = """We test:
- Opus
- Sonnet
Both refuse.

+ Opus
+ Sonnet
  wrapped here
Both refuse.

/ Opus: the big one
Both refuse.

1. Opus
2. Sonnet
3. Haiku
"""
    assert sentence_lines(text) == [f"lines 7-8: {RUNS}"]


def test_more_abbreviations_in_either_case_end_no_sentence():
    text = """See fig. A and eq. B and sec. C.
Two models, viz. Opus and Sonnet, refuse.
Martin Luther King Jr. Day is a holiday.
See Ch. B, Thm. C and App. F of Vol. G.
It said "wait... I refuse" and stopped.
"""
    assert sentence_lines(text) == []


def test_a_quoted_question_or_a_run_in_heading_ends_no_sentence():
    text = """Asked "Is this legal?" Opus says no.
*Setup.* We train three models.
- _Note._ This is one.
*Setup.* We train. Then we test.
"""
    assert sentence_lines(text) == [f'line 4: {TWO} "Then we"']


def test_content_blocks_side_by_side_in_code_are_separate_prose():
    text = """#table(
  [See], [Fig. A],
  [Panel], [Fig. A shows it],
)
#if draft [Draft only. Really.] else [Final. Yes.]
"""
    assert sentence_lines(text) == [
        f'line 5: {TWO} "Really."',
        f'line 5: {TWO} "Yes."',
    ]


def test_a_code_block_is_not_prose_whatever_opens_it():
    for opener in ("#{", "#context {", "#if x {", "#for x in xs {", "#while x {"):
        text = f"{opener}\n  let rate = hits\n  let share = rate\n}}\n"
        assert sentence_lines(text) == [], opener
    assert sentence_lines('#include "a. B.typ"\n') == []


def test_a_url_and_empty_raw_text_hide_nothing_after_them():
    text = """See https://example.com/page. Then more.
Empty `` raw. Then more.
"""
    assert sentence_lines(text) == [
        f'line 1: {TWO} "Then more."',
        f'line 2: {TWO} "Then more."',
    ]


def test_a_line_break_call_or_a_citation_after_the_period_ends_the_line():
    text = """Line one #linebreak()
Line two.
It holds. @smith2020
Then more.
It holds. #cite(<a>)
Then more.
"""
    assert sentence_lines(text) == []


def test_two_sentences_that_start_alike_on_a_line_are_named_once():
    text = 'First. Got #n("a") results. Second failed. Got #n("b") more.\n'
    assert sentence_lines(text) == [
        f'line 1: {TWO} "Got #"',
        f'line 1: {TWO} "Second failed."',
    ]
