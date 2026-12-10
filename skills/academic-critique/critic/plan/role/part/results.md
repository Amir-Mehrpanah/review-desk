# Plan critic: a results part

Checks for a plan: asked of the goal-tree node and its children before anything under it is written, and of the assembled text once it exists. Default tag in brackets.

- `C:C-E1` [BLOCKING] Is the evidence a sequence of declarative statements ordered by the argument, not by the order of experiments? Flag an experiment-by-experiment order. (Mensh-Kording; Whitesides)
- `C:C-E2` [TASTE] Does the first results paragraph summarise the approach and any key new method? Flag results with no setup. (Mensh-Kording)
- `C:C-E3` [BLOCKING] Empirical work: for each reported gain, is there evidence isolating what produced it? Flag a gain with no ablation or control. (Lipton-Steinhardt; Nanda)
- `C:C-E4` [BLOCKING] Does each experiment name the claim it supports? Flag an experiment that supports no claim. (Nanda)
