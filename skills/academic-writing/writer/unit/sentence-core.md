# Writer: subject, verb and parsing

How the core of each sentence is built so it reads in one pass.

- `W:N-O4` Keep introductory phrases short, so the subject and main verb arrive early.
- `W:N-B1` Put the verb right after its subject; put nothing long between them.
- `W:N-B2` Put the action of each clause in its verb, not in a noun carried by an empty verb ("compare", not "perform a comparison").
- `W:N-B3` Make the grammatical subject the character the sentence is about; in a sentence about the authors' own work the character is "we" (`W:N-B8`).
- `W:N-B4` Do not build a long abstract subject; define it in one sentence and act on it in the next.
- `W:N-B5` Use a nominalisation only to refer back to an action already stated.
- `W:N-B6` Choose active or passive by which one puts old information first and the character in the subject; keep the agent of every action recoverable.
- `W:N-B7` Give each verb a subject that can perform it; models, methods and data do not "try", "want", "think" or "understand".
- `W:N-B8` The authors are the actors: a sentence about their own work has "we" as its subject and names their paper only as where the work is, in an adverbial ("in", "with", "of" the paper); an included paper, or a group of them, is never the subject of a verb. Use "we" also for author and reader together, or in place of an agentless passive, and use it consistently. `unit_check.py --genre kappa|thesis` flags a paper as subject.
- `W:N-B9` Write so the sentence parses left to right without backtracking.
- `W:N-B10` Keep "that" after "assume", "suppose" and "show" when a clause follows.
- `W:N-B11` Give every "this", "that", "these" and "it" one nearby referent; prefer "this" followed by a noun.
- `W:N-B18` Prefer the affirmative to the negative.
- `W:N-B19` Do not hang a subordinate clause on a subordinate clause, and split a sentence that does two unrelated jobs. Fix a long sentence by splitting it or by cutting what has no job.
