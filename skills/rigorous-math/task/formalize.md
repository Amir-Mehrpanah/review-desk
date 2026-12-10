# Formalizing an informal claim

Use for an informal English claim ("make this precise", "what would the theorem be"). Plain English is underspecified in scope, quantifier order, and strength, so there is no unique formalization. Producing one and proceeding to prove it hides that choice from the user.

Offer at least three candidate statements that differ substantively - in strength, in quantifier order, in whether the claim is worst-case or average-case, in whether constants are explicit. For each, give:

1. the formal statement;
2. the assumptions it requires;
3. an estimate of proof difficulty, and by what route;
4. what the informal claim it fails to capture.

Where the objects exist in Mathlib, also write each candidate as a Lean statement with a `sorry` proof and compile it with `lean_check.py`: a typechecking statement is unambiguous about quantifiers and types, and its hypotheses can be compared line by line. **Do not prove any of them at this stage.** The purpose is to let the user choose what they actually meant.

Then audit the assumptions explicitly. For each: is it satisfied by realistic models and data, or only by a construction designed to make the proof work? Is it standard in the literature, and if so, where? Can it be weakened at the cost of a weaker conclusion?

Close by asking the user which formalization to pursue. Formalizing usually ends by offering to plan the proof of the chosen statement.

Anti-pattern: presenting a single formalization of an informal claim as though it were the only one.
