# Planning a proof of a hard statement

Use when the statement is too large to attack directly ("how would I prove this"). The goal is a decomposition, not a proof.

Advance a few steps from the assumptions and a few steps back from the target, then ask which intermediate statements would close the gap. Turn each into a lemma with a precise statement.

Good decompositions have two properties. The lemmas are meaningful in isolation, so a reader can assess each one without holding the whole argument in mind. And failure is localized: if a lemma turns out to be false, only that lemma must be repaired, and the rest of the structure survives. A monolithic proof has neither property.

Deliver:
- the lemma statements, with the assumptions each needs;
- the dependency structure, as a DAG showing which lemmas feed which;
- the argument that the lemmas together imply the target;
- a difficulty and risk estimate per lemma, flagging the one most likely to fail;
- any assumption that looks contrived, with a note on how to weaken it.

Planning ends by offering to prove a specific lemma.
