# Text critic: a claim sentence

Checks for written text. Default tag in brackets.

- `C:N-B16` [BLOCKING] Is the claim hedged once, at the strength the evidence supports? Flag stacked hedges, and a missing hedge on partial evidence. (Duke; Nanda)
- `C:N-B17` [BLOCKING] Is "obviously", "clearly" or "it is easy to see" used only where the intended reader would agree unaided and it is true? Flag it otherwise. (Halmos; Duke)
- `C:D-8` [BLOCKING] Is speculation or intuition written in the grammar of established fact? Flag it; every statement shows its status (proved, shown empirically, conjectured, shown later, not known). (Halmos; Lipton-Steinhardt)
- `C:D-9` [BLOCKING] Could a sceptical expert falsify the sentence as worded with one counterexample? Flag it. (Lipton)
- `C:D-10` [BLOCKING] Does the claim carry the scope its evidence supports? Flag a claim wider than the evidence. (Nanda; Lipton-Steinhardt)
- `C:OS-4` [BLOCKING] Is it clear whether the claim is cited or established here, and whether it is theoretical or empirical? Flag an ambiguous one. (user)
- `C:OS-6` [BLOCKING] Is a theoretical claim neither weaker nor stronger than the theorem, and does an empirical one carry the scope and conditions of the evidence? Flag the drift. (user)
- `C:OS-8` [BLOCKING] Does the claim have support in the text or a citation? Flag an unsupported claim as a problem to report; never supply invented support. (user)
- `C:OS-9` [BLOCKING] Is the claim inflated ("reveals", "fundamental", "surprisingly", "significantly" without a test) or general beyond the theorem's hypotheses or the models and data run? Flag the overclaim. (user)
- `C:OS-10` [BLOCKING] Does the verb match the support: proven gives "we show", observed gives "we observe" or "suggests", untested gives no claim? Flag a mismatch. (user)
