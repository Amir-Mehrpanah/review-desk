# Lemmas, propositions and theorems: verify each in isolation

A lemma, proposition or theorem with a proof is a composite node of a mathematical text. **Verify each composite node in isolation.** Before checking the proof of a lemma or proposition, extract it into a self-contained text: its statement, an explicit list of every hypothesis it is entitled to use, and its proof - and nothing else from the surrounding document. Check the proof against that list alone.

The reason is that context leaks silently. When a lemma is verified while the ambient assumptions of the paper are still in view, a proof that quietly relies on an upstream assumption it never declares reads as correct, because the missing hypothesis is supplied by the reader's memory rather than by the lemma. The defect surfaces only later, when the lemma is reused in a setting where that assumption does not hold. Isolation converts this into an immediate, visible failure: any fact the proof appeals to that does not appear in the extracted hypothesis list is a leak, and should be reported as such even when the fact is true in the paper's setting.

Where a genuinely fresh context is available - a subagent, a separate session - verify there. Otherwise perform the extraction explicitly in writing first, and check against the extracted text rather than against recollection of the document.

Report the outcome as either "self-contained and verified" or "verified only under additional hypotheses X, Y, which the statement does not declare".

Anti-pattern: verifying a lemma with the whole document in view, so that a hypothesis it silently borrows from upstream is supplied by the reader instead of being caught as undeclared.
